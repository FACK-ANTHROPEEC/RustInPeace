"""Code generator: lowers a checked rustinpeace AST into a self-contained .py.

The output is what a "real" Rust compiler would call the binary: a Python file
under target/debug/<name>.py. CPython is the backend. (The only backend that
matters, obviously.)
"""
import builtins
import keyword

from . import ast_nodes as A
from .checker import (
    array_parts, base, is_tuple, parse_format, split_args, trait_attr, tuple_elems, type_head,
)
from .checker_types import subst_type
from .diagnostics import CompileError
from .runtime_source import RUNTIME
from .types import is_mut_ref, is_ref, strip_ref_once, unwrap_generic, unwrap_generic_args


def _is_mut_mut_ref(t):
    return bool(t) and is_mut_ref(t) and is_mut_ref(strip_ref_once(t))

_INT_SPEC = {
    "i8": (8, True), "i16": (16, True), "i32": (32, True),
    "i64": (64, True), "i128": (128, True), "isize": (64, True),
    "u8": (8, False), "u16": (16, False), "u32": (32, False),
    "u64": (64, False), "u128": (128, False), "usize": (64, False),
}
_INT_PARSE_SPEC = _INT_SPEC
_FLOAT_PRIMS = frozenset(("f32", "f64"))
_SCALAR_PRIMS = frozenset(_INT_SPEC) | _FLOAT_PRIMS | frozenset(("bool", "char"))

_PY_TYPES = {
    **{k: "int" for k in _INT_SPEC},
    **{k: "float" for k in _FLOAT_PRIMS},
    "bool": "bool",
    "char": "str",
    "String": "str",
    "str": "str",
    "()": "None",
}


def sanitize(name):
    if name in keyword.kwlist or hasattr(builtins, name) or name.startswith("_rp_"):
        return name + "_"
    return name


def py_type(t):
    t = base(t)
    if t in _PY_TYPES:
        return _PY_TYPES[t]
    if unwrap_generic(t, "Vec") is not None:
        return "list"
    return None


def is_scalar_mut_ref(t):
    """`&mut i64` and friends: Python ints are immutable, so these are boxed `[value]`."""
    return is_mut_ref(t) and base(t) in _SCALAR_PRIMS


def _int_code(ty):
    bits, signed = _INT_SPEC.get(ty, (64, True))
    return bits, ("True" if signed else "False")


def _int_op_expr(op, old, rhs, ty, loc):
    """Width-aware integer arithmetic expression for `old <op> rhs`."""
    bits, sg = _int_code(ty)
    if op == "+":
        return f"_rp_iadd_w({old}, {rhs}, {bits}, {sg}, {loc})"
    if op == "-":
        return f"_rp_isub_w({old}, {rhs}, {bits}, {sg}, {loc})"
    if op == "*":
        return f"_rp_imul_w({old}, {rhs}, {bits}, {sg}, {loc})"
    if op == "/":
        return f"_rp_idiv_w({old}, {rhs}, {bits}, {sg}, {loc})"
    if op == "%":
        return f"_rp_imod_w({old}, {rhs}, {bits}, {sg}, {loc})"
    if op == "<<":
        return f"_rp_shl({old}, {rhs}, {bits}, {sg}, {loc})"
    if op == ">>":
        return f"_rp_shr({old}, {rhs}, {bits}, {sg}, {loc})"
    return f"({old} {op} {rhs})"


class CodeGen:
    def __init__(self, program, filename="<source>", hir=None):
        self.program = program
        self.filename = filename
        self.hir = hir
        self.lines = []
        self.ind = 0
        self.scopes = []
        self.tmp = 0
        self.ret_stack = []
        self.fn_py = {}
        self.struct_py = {}
        self.enum_py = {}
        self.variant_cls = {}
        self.glob_variant_cls = {}
        self.assoc_py = {}
        self.method_attr = {}       # (target, method) -> python attribute name
        self.from_conv_py = {}      # (src type, dst type) -> generated `From::from` fn name
        self.drop_scopes = []       # stack of [python var names] needing Drop at scope exit
        self._closure_bases = []    # scope depth where each active closure starts
        self._closure_caps = []     # captured outer python names for each active closure
        self.loop_depths = []       # len(drop_scopes) at each enclosing loop body
        self._drop_cache = {}
        self.drop_types = set()
        if hir is not None:
            self.drop_types = set(hir.trait_impls.get("Drop", {}).keys())
        else:
            for it in program.items:
                if isinstance(it, A.ImplBlock) and it.trait_name == "Drop":
                    self.drop_types.add(it.target)
        self._struct_fields = {}
        self._enum_fields = {}
        self._tparam_map = {}
        for it in program.items:
            if isinstance(it, A.StructDecl):
                self._struct_fields[it.name] = list(it.fields)
                self._tparam_map[it.name] = list(getattr(it, "tparams", []) or [])
            elif isinstance(it, A.EnumDecl):
                self._enum_fields[it.name] = dict(it.variants)
                self._tparam_map[it.name] = list(getattr(it, "tparams", []) or [])
        self.has_main = False
        if hir is not None:
            self.copy_types = set(hir.copy_types)
            self.consts = {
                k: (v[1] if isinstance(v, tuple) and len(v) == 2 and isinstance(v[0], str) else v)
                for k, v in hir.consts.items()
            }
        else:
            self.copy_types = {it.name for it in program.items
                               if isinstance(it, (A.StructDecl, A.EnumDecl))
                               and "Copy" in (getattr(it, "derives", []) or [])}
            self.consts = {it.name: getattr(it, "evaluated", 0) for it in program.items
                           if isinstance(it, A.ConstDecl)}
        self.static_py = {}

    def _node_ty(self, node):
        if self.hir is not None:
            ty = self.hir.node_types.get(id(node))
            if ty is not None:
                return ty
        return getattr(node, "ty", None)

    def _populate_glob_variants(self):
        if self.hir is not None:
            for vname, target in self.hir.glob_variants.items():
                if target in self.variant_cls:
                    self.glob_variant_cls[vname] = self.variant_cls[target]
            return
        for item in self.program.items:
            if isinstance(item, A.UseDecl):
                parts = getattr(item, "path", None) or []
                if len(parts) == 2 and parts[1] == "*":
                    ename = parts[0]
                    for (ev_enum, ev_name), vcls in self.variant_cls.items():
                        if ev_enum == ename:
                            self.glob_variant_cls[ev_name] = vcls

    def needs_drop(self, t):
        """Does dropping a value of type `t` run any user destructor?"""
        t = (t or "").strip()
        if not t or is_ref(t):
            return False
        if t in self._drop_cache:
            return self._drop_cache[t]
        self._drop_cache[t] = False
        res = False
        if t in self.drop_types or type_head(t)[0] in self.drop_types:
            res = True
        elif is_tuple(t):
            res = any(self.needs_drop(x) for x in tuple_elems(t))
        else:
            ap = array_parts(t)
            if ap is not None:
                res = self.needs_drop(ap[0])
            else:
                head, args = type_head(t)
                if head == "Vec" and args:
                    res = self.needs_drop(args[0])
                elif head == "Box" and args:
                    res = self.needs_drop(args[0])
                elif head == "Option" and args:
                    res = self.needs_drop(args[0])
                elif head == "Result" and args:
                    res = any(self.needs_drop(a) for a in args)
                elif head in self._struct_fields:
                    fields = self._struct_fields[head]
                    tps = [tp.name for tp in (self._tparam_map.get(head, []))]
                    for _fn, ft in fields:
                        if tps and args and len(tps) == len(args):
                            ft = subst_type(ft, dict(zip(tps, args))) if 'subst_type' in globals() else ft
                        if self.needs_drop(ft):
                            res = True
                            break
                elif head in self._enum_fields:
                    tps = [tp.name for tp in (self._tparam_map.get(head, []))]
                    for _vn, fts in self._enum_fields[head].items():
                        for ft in (fts or []):
                            if tps and args and len(tps) == len(args):
                                ft = subst_type(ft, dict(zip(tps, args))) if 'subst_type' in globals() else ft
                            if self.needs_drop(ft):
                                res = True
                                break
                        if res:
                            break
        self._drop_cache[t] = res
        return res

    def needs_cp(self, t):
        """Does this static type contain a user type that derives `Copy`?"""
        t = (t or "").strip()
        if not t or is_ref(t):
            return False
        if t in self.copy_types:
            return True
        ap = array_parts(t)
        if ap is not None:
            return self.needs_cp(ap[0])
        if is_tuple(t):
            return any(self.needs_cp(x) for x in tuple_elems(t))
        opt_inner = unwrap_generic(t, "Option")
        if opt_inner is not None:
            return self.needs_cp(opt_inner)
        res_args = unwrap_generic_args(t, "Result")
        if res_args is not None:
            return len(res_args) == 2 and any(self.needs_cp(x) for x in res_args)
        head, args = type_head(t)
        if head in self.copy_types:
            return True
        return args is not None and any(self.needs_cp(a) for a in args)

    def gen_typed_value(self, e, ty=None):
        code = self.gen_expr(e)
        if self.needs_cp(ty or getattr(e, "ty", "")):
            return f"_rp_cp({code})"
        return code

    # ------------------------------------------------------------- helpers
    def emit(self, s):
        self.lines.append("    " * self.ind + s)

    def fresh(self, base_="t"):
        self.tmp += 1
        return f"_rp_{base_}{self.tmp}"

    def loc(self, node):
        """Source location string for panic sites: `file.rs:line:col`."""
        sp = getattr(node, "span", node)
        if sp is None:
            return repr(self.filename)
        return repr(f"{self.filename}:{sp.line}:{sp.col}")

    def push_scope(self):
        self.scopes.append({})

    def pop_scope(self):
        self.scopes.pop()

    def declare(self, name):
        cur = self.scopes[-1]
        if name in cur:
            return cur[name]
        py = sanitize(name)
        used = set()
        for s in self.scopes:
            used.update(s.values())
        base_name = py
        n = 1
        while py in used:
            py = f"{base_name}_{n}"
            n += 1
        cur[name] = py
        return py

    def lookup(self, name):
        for idx in range(len(self.scopes) - 1, -1, -1):
            s = self.scopes[idx]
            if name in s:
                pyn = s[name]
                if self._closure_bases and idx < self._closure_bases[-1]:
                    self._closure_caps[-1].add(pyn)
                return pyn
        raise CompileError(
            f"internal codegen error: name `{name}` was not declared (please report, slowly)")

    # ---------------------------------------------------------- entrypoint
    def gen(self):
        self.lines.append(RUNTIME.strip("\n"))
        self.lines.append("")
        for item in self.program.items:
            if isinstance(item, A.FnDecl):
                self.fn_py[item.name] = sanitize(item.name)
                if item.name == "main":
                    self.has_main = True
        for item in self.program.items:
            if isinstance(item, A.ExternCrate):
                pass
            elif isinstance(item, A.StructDecl):
                self.gen_struct(item)
            elif isinstance(item, A.EnumDecl):
                self.gen_enum(item)
        self._populate_glob_variants()
        for item in self.program.items:
            if isinstance(item, A.ImplBlock):
                if item.trait_name is not None:
                    self.gen_trait_impl(item)
                else:
                    self.gen_impl(item)
        self.scopes = [{}]
        for item in self.program.items:
            if isinstance(item, A.StaticDecl):
                self.static_py[item.name] = self.declare(item.name)
        for item in self.program.items:
            if isinstance(item, A.StaticDecl):
                self.emit(f"{self.static_py[item.name]} = {self.gen_typed_value(item.expr, item.ty)}")
        for item in self.program.items:
            if isinstance(item, A.FnDecl):
                self.gen_fn(item)
        if self.has_main:
            self.lines.append("")
            self.lines.append('if __name__ == "__main__":')
            self.lines.append(f"    {self.fn_py['main']}()")
        return "\n".join(self.lines) + "\n"

    # ------------------------------------------------------------- classes
    def gen_struct(self, item):
        cls = self.struct_py[item.name] = sanitize(item.name)
        fields = [(f, ("f" + f if f.isdigit() else sanitize(f))) for f, _ in item.fields]
        self.emit(f"class {cls}:")
        self.ind += 1
        if "Copy" in (getattr(item, "derives", []) or []):
            self.emit("_rp_copy = True")
        if fields:
            slots = ", ".join(f'"{pyf}"' for _, pyf in fields)
            if len(fields) == 1:
                slots += ","
            self.emit(f"__slots__ = ({slots})")
            params = ", ".join(pyf for _, pyf in fields)
            self.emit(f"def __init__(self, {params}):")
            self.ind += 1
            for _, pyf in fields:
                self.emit(f"self.{pyf} = {pyf}")
            self.ind -= 1
        else:
            self.emit("__slots__ = ()")
            self.emit("def __init__(self):")
            self.ind += 1
            self.emit("pass")
            self.ind -= 1
        self.emit("def __repr__(self):")
        self.ind += 1
        if fields and getattr(item, "tuple", False):
            pieces = []
            for i, (_, pyf) in enumerate(fields):
                pieces.append(f"_rp_debug(self.{pyf})")
                if i < len(fields) - 1:
                    pieces.append(repr(", "))
            self.emit("return " + repr(item.name + "(") + " + "
                      + " + ".join(pieces) + " + " + repr(")"))
        elif fields:
            pieces = []
            for i, (rf, pyf) in enumerate(fields):
                pieces.append(repr(rf + ": "))
                pieces.append(f"_rp_debug(self.{pyf})")
                if i < len(fields) - 1:
                    pieces.append(repr(", "))
            self.emit("return " + repr(item.name + " { ") + " + "
                      + " + ".join(pieces) + " + " + repr(" }"))
        else:
            self.emit(f"return {item.name!r}")
        self.ind -= 1
        if "PartialEq" in (getattr(item, "derives", []) or []):
            self.emit("def __eq__(self, other):")
            self.ind += 1
            self.emit(f"if not isinstance(other, {cls}):")
            self.ind += 1
            self.emit("return NotImplemented")
            self.ind -= 1
            if fields:
                cond = " and ".join(f"self.{pyf} == other.{pyf}" for _, pyf in fields)
                self.emit(f"return {cond}")
            else:
                self.emit("return True")
            self.ind -= 1
        self.ind -= 1
        self.emit("")

    def gen_enum(self, item):
        cls = self.enum_py[item.name] = sanitize(item.name)
        self.emit(f"class {cls}:")
        self.ind += 1
        if "Copy" in (getattr(item, "derives", []) or []):
            self.emit("_rp_copy = True")
        self.emit("__slots__ = ()")
        self.emit("def __repr__(self):")
        self.ind += 1
        self.emit("return self.__class__.__name__")
        self.ind -= 1
        self.ind -= 1
        for vname, fts in item.variants:
            vcls = f"{cls}_{sanitize(vname)}"
            self.variant_cls[(item.name, vname)] = vcls
            n = len(fts) if fts else 0
            self.emit("")
            self.emit(f"class {vcls}({cls}):")
            self.ind += 1
            if n:
                slots = ", ".join(f'"f{i}"' for i in range(n))
                if n == 1:
                    slots += ","
                self.emit(f"__slots__ = ({slots})")
                params = ", ".join(f"f{i}" for i in range(n))
                self.emit(f"def __init__(self, {params}):")
                self.ind += 1
                for i in range(n):
                    self.emit(f"self.f{i} = f{i}")
                self.ind -= 1
                self.emit("def __repr__(self):")
                self.ind += 1
                body = " + \", \" + ".join(f"_rp_debug(self.f{i})" for i in range(n))
                self.emit(f"return {vname!r} + \"(\" + {body} + \")\"")
                self.ind -= 1
            else:
                self.emit("__slots__ = ()")
                self.emit("def __repr__(self):")
                self.ind += 1
                self.emit(f"return {vname!r}")
                self.ind -= 1
            if "PartialEq" in (getattr(item, "derives", []) or []):
                self.emit("def __eq__(self, other):")
                self.ind += 1
                self.emit("if type(other) is not type(self):")
                self.ind += 1
                self.emit("return NotImplemented")
                self.ind -= 1
                if n:
                    cond = " and ".join(f"self.f{i} == other.f{i}" for i in range(n))
                    self.emit(f"return {cond}")
                else:
                    self.emit("return True")
                self.ind -= 1
            self.ind -= 1
        self.emit("")

    def gen_impl(self, item):
        cls = self.struct_py.get(item.target) or self.enum_py.get(item.target) or sanitize(item.target)
        field_names = {sanitize(f) for f, _ in self.program_fields(item.target)}
        for m in item.methods:
            has_self = bool(m.params) and m.params[0].name == "self"
            pyfn = f"{cls}_{sanitize(m.name)}"
            if has_self:
                self.gen_fn(m, name_override=pyfn)
                attr = sanitize(m.name)
                if attr in field_names or attr in ("__init__", "__slots__", "__repr__"):
                    attr = attr + "__method"
                self.method_attr[(item.target, m.name)] = attr
                self.emit(f"{cls}.{attr} = {pyfn}")
            else:
                self.assoc_py[(item.target, m.name)] = pyfn
                self.gen_fn(m, name_override=pyfn)
            self.emit("")

    def gen_trait_impl(self, item):
        cls = self.struct_py.get(item.target) or self.enum_py.get(item.target) or sanitize(item.target)
        trait = item.trait_name
        if trait == "From" and item.methods:
            m = item.methods[0]
            src = base(m.params[0].ty)
            dst = base(m.ret)
            pyfn = f"_rp_from_{sanitize(src)}_{sanitize(dst)}"
            self.from_conv_py[(src, dst)] = pyfn
            self.gen_fn(m, name_override=pyfn)
            self.emit("")
            return
        for m in item.methods:
            pyfn = f"{cls}_{sanitize(trait)}_{sanitize(m.name)}"
            self.gen_fn(m, name_override=pyfn)
            attr = trait_attr(trait, m.name)
            self.emit(f"{cls}.{attr} = {pyfn}")
            if trait == "Drop" and m.name == "drop":
                self.emit(f"{cls}._rp_drop_impl = {pyfn}")
            self.emit("")
            if trait == "Iterator" and m.name == "next":
                bridge = f"_rp_iter_next_{cls}"
                self.emit(f"def {bridge}(self):")
                self.ind += 1
                self.emit(f"_r = self.{attr}()")
                self.emit("if _r is None:")
                self.ind += 1
                self.emit("raise StopIteration")
                self.ind -= 1
                self.emit("return _r.value")
                self.ind -= 1
                self.emit(f"{cls}.__next__ = {bridge}")
                self.emit(f"{cls}.__iter__ = lambda self: self")
                self.emit("")
        # default methods provided by the trait but not overridden here
        overridden = {m.name for m in item.methods}
        decl = next((it for it in self.program.items
                     if isinstance(it, A.TraitDecl) and it.name == trait), None)
        if decl is not None:
            for m in decl.methods:
                if m.name in overridden or m.body is None:
                    continue
                pyfn = f"{cls}_{sanitize(trait)}_{sanitize(m.name)}"
                self.gen_fn(m, name_override=pyfn)
                self.emit(f"{cls}.{trait_attr(trait, m.name)} = {pyfn}")
                if trait == "Drop" and m.name == "drop":
                    self.emit(f"{cls}._rp_drop_impl = {pyfn}")
                self.emit("")

    def program_fields(self, target):
        for item in self.program.items:
            if isinstance(item, A.StructDecl) and item.name == target:
                return item.fields
        return []

    # ----------------------------------------------------------- functions
    def gen_fn(self, fn, name_override=None):
        py_name = name_override or self.fn_py.get(fn.name, sanitize(fn.name))
        self.push_scope()
        params_py = []
        for p in fn.params:
            pyn = self.declare(p.name)
            t = None if pyn == "self" else py_type(p.ty)
            if t and t != "None":
                params_py.append(f"{pyn}: {t}")
            else:
                params_py.append(pyn)
        rt = py_type(fn.ret)
        ret_ann = f" -> {rt}" if (rt and rt != "None") else ""
        self.emit(f"def {py_name}({', '.join(params_py)}){ret_ann}:")
        self.ind += 1
        self.ret_stack.append(fn.ret)
        self.gen_block(fn.body, "return")
        self.ret_stack.pop()
        self.ind -= 1
        self.pop_scope()
        self.emit("")

    def _emit_drops_from(self, depth0, exclude=()):
        for sc in reversed(self.drop_scopes[depth0:]):
            for p in reversed(sc):
                if p not in exclude:
                    self.emit(f"_rp_drop({p})")

    def _emit_all_drops(self, exclude=()):
        self._emit_drops_from(0, exclude)

    def _exclude_moved_return(self, expr):
        """If a returned expression moves a local out, don't drop it."""
        if isinstance(expr, A.Ident):
            try:
                return {self.lookup(expr.name)}
            except CompileError:
                return set()
        return set()

    def gen_block(self, block, tail_mode="void"):
        self.push_scope()
        self.drop_scopes.append([])
        start = len(self.lines)
        terminated = False
        try:
            for s in block.stmts:
                self.gen_stmt(s)
            if block.tail is not None:
                if tail_mode == "return":
                    terminated = self.gen_tail_return(block.tail)
                else:
                    self.gen_expr_stmt(block.tail)
                    terminated = isinstance(block.tail, (A.Break, A.Continue, A.Return))
            if not terminated:
                self._emit_drops_from(len(self.drop_scopes) - 1)
            if len(self.lines) == start:
                self.emit("pass")
        finally:
            self.drop_scopes.pop()
            self.pop_scope()

    def gen_block_into(self, block, target):
        """Emit a block whose tail expression is assigned to `target`."""
        self.push_scope()
        self.drop_scopes.append([])
        start = len(self.lines)
        terminated = False
        try:
            for s in block.stmts:
                self.gen_stmt(s)
            if block.tail is not None:
                if target is None:
                    self.gen_expr_stmt(block.tail)
                    terminated = isinstance(block.tail, (A.Break, A.Continue, A.Return))
                elif isinstance(block.tail, (A.Break, A.Continue, A.Return)):
                    self.gen_stmt(block.tail)
                    terminated = True
                else:
                    val = self.gen_expr(block.tail)
                    if self.needs_cp(getattr(block.tail, "ty", "")):
                        val = f"_rp_cp({val})"
                    tmp = self.fresh("blk")
                    self.emit(f"{tmp} = {val}")
                    self._emit_drops_from(len(self.drop_scopes) - 1)
                    self.emit(f"{target} = {tmp}")
                    terminated = True
            if not terminated:
                self._emit_drops_from(len(self.drop_scopes) - 1)
            if len(self.lines) == start:
                self.emit("pass")
        finally:
            self.drop_scopes.pop()
            self.pop_scope()

    def gen_tail_return(self, expr):
        ret = self.ret_stack[-1]
        if isinstance(expr, (A.Break, A.Continue, A.Return)):
            self.gen_stmt(expr)
            return True
        if ret == "()":
            self.gen_expr_stmt(expr)
            return False
        val = self.gen_typed_value(expr)
        exclude = self._exclude_moved_return(expr)
        if self.drop_scopes:
            tmp = self.fresh("ret")
            self.emit(f"{tmp} = {val}")
            self._emit_all_drops(exclude)
            self.emit(f"return {tmp}")
        else:
            self.emit(f"return {val}")
        return True

    # ---------------------------------------------------------- statements
    def gen_stmt(self, s):
        if isinstance(s, A.Let):
            self.gen_let(s)
        elif isinstance(s, A.ExprStmt):
            self.gen_expr_stmt(s.expr)
        elif isinstance(s, A.Return):
            if s.expr is None:
                self._emit_all_drops()
                self.emit("return")
            else:
                val = self.gen_typed_value(s.expr)
                exclude = self._exclude_moved_return(s.expr)
                if self.drop_scopes:
                    tmp = self.fresh("ret")
                    self.emit(f"{tmp} = {val}")
                    self._emit_all_drops(exclude)
                    self.emit(f"return {tmp}")
                else:
                    self.emit(f"return {val}")
        elif isinstance(s, A.While):
            self.gen_while(s)
        elif isinstance(s, A.WhileLet):
            self.gen_while_let(s)
        elif isinstance(s, A.Loop):
            self.emit("while True:")
            self.ind += 1
            self.loop_depths.append(len(self.drop_scopes))
            self.gen_block(s.body, "void")
            self.loop_depths.pop()
            self.ind -= 1
        elif isinstance(s, A.For):
            self.gen_for(s)
        elif isinstance(s, A.Break):
            if self.loop_depths:
                self._emit_drops_from(self.loop_depths[-1])
            self.emit("break")
        elif isinstance(s, A.Continue):
            if self.loop_depths:
                self._emit_drops_from(self.loop_depths[-1])
            self.emit("continue")
        elif isinstance(s, A.UnsafeStmt):
            self.gen_block(s.body, "void")
        else:
            raise CompileError(f"internal codegen error: unhandled statement {type(s).__name__}")

    def gen_let(self, s):
        val = self.gen_typed_value(s.value, s.ty)
        if s.pat is not None:
            if s.pat.items is None:
                if s.pat.name == "_":
                    self.emit(val)
                    return
                pyn = self.declare(s.pat.name)
                self.emit(f"{pyn} = {val}")
                return
            if not s.pat.items:
                self.emit(val)
                return
            names = []
            for item in s.pat.items:
                if item.items is not None:
                    raise CompileError("internal codegen error: nested let pattern", span=item.span)
                if item.name == "_":
                    names.append(self.fresh("discard"))
                else:
                    names.append(self.declare(item.name))
            self.emit(f"{', '.join(names)} = {val}")
            return
        if s.name == "_":
            self.emit(val)
            return
        pyn = self.declare(s.name)
        self.emit(f"{pyn} = {val}")
        vty = getattr(s, "ty", None) or getattr(s.value, "ty", "")
        if self.needs_drop(vty):
            if self.drop_scopes:
                self.drop_scopes[-1].append(pyn)
            if isinstance(s.value, A.Ident) and self.needs_drop(getattr(s.value, "ty", "")):
                try:
                    src = self.lookup(s.value.name)
                except CompileError:
                    src = None
                if src and src != pyn:
                    self.emit(f"{src} = None")

    def gen_while(self, s):
        self.emit("while True:")
        self.ind += 1
        cond = self.gen_expr(s.cond)
        self.emit(f"if not ({cond}):")
        self.ind += 1
        self.emit("break")
        self.ind -= 1
        self.loop_depths.append(len(self.drop_scopes))
        self.gen_block(s.body, "void")
        self.loop_depths.pop()
        self.ind -= 1

    def gen_while_let(self, s):
        self.push_scope()
        self.emit("while True:")
        self.ind += 1
        tmp = self.fresh("wl")
        val = self.gen_expr(s.value)
        self.emit(f"{tmp} = {val}")
        cond, binds = self.gen_pattern(s.pattern, tmp)
        self.emit(f"if not ({cond}):")
        self.ind += 1
        self.emit("break")
        self.ind -= 1
        for name, acc, bty in binds:
            pyn = self.declare(name)
            self.emit(f"{pyn} = {self._bind_rhs(acc, bty)}")
        self.gen_block(s.body, "void")
        self.ind -= 1
        self.pop_scope()

    def gen_expr_stmt(self, e):
        if isinstance(e, A.Assign) and getattr(e, "op", None):
            if isinstance(e.place, A.Unary) and e.place.op == "*":
                if isinstance(e.place.expr, A.Ident):
                    ref = self.lookup(e.place.expr.name)
                else:
                    ref = self.fresh("ref")
                    self.emit(f"{ref} = {self.gen_expr(e.place.expr)}")
                old = f"{ref}[0]"
                rhs = self.gen_expr(e.value)
                lt = base(getattr(e.place, "ty", ""))
                if lt in _INT_SPEC:
                    val = _int_op_expr(e.op, old, rhs, lt, self.loc(e))
                elif lt in _FLOAT_PRIMS and e.op in ("/", "%"):
                    helper = "_rp_fdiv" if e.op == "/" else "_rp_fmod"
                    val = f"{helper}({old}, {rhs})"
                else:
                    val = f"({old} {e.op} {rhs})"
                self.emit(f"{ref}[0] = {val}")
                return
            old = self.gen_expr(e.place)
            rhs = self.gen_expr(e.value)
            lt = base(getattr(e.place, "ty", ""))
            if lt in _INT_SPEC:
                val = _int_op_expr(e.op, old, rhs, lt, self.loc(e))
            elif lt in _FLOAT_PRIMS and e.op in ("/", "%"):
                helper = "_rp_fdiv" if e.op == "/" else "_rp_fmod"
                val = f"{helper}({old}, {rhs})"
            else:
                val = f"({old} {e.op} {rhs})"
            if isinstance(e.place, A.Index):
                recv = self.gen_expr(e.place.recv)
                idx = self.gen_expr(e.place.index)
                self.emit(f"_rp_set_index({recv}, {idx}, {val}, {self.loc(e.place)})")
            else:
                self.emit(f"{self.gen_place(e.place)} = {val}")
            return
        if isinstance(e, A.Assign):
            val = self.gen_typed_value(e.value)
            if isinstance(e.place, A.Unary) and e.place.op == "*":
                if isinstance(e.place.expr, A.Ident):
                    inner = e.place.expr
                    ity = getattr(inner, "ty", "")
                    if _is_mut_mut_ref(ity) or is_scalar_mut_ref(ity):
                        self.emit(f"{self.lookup(inner.name)}[0] = {val}")
                        return
                    raise CompileError(
                        "assignment through `&mut` is only supported through a `&mut &mut T` in this compiler",
                        span=e.span)
                ref = self.gen_expr(e.place.expr)
                self.emit(f"{ref}[0] = {val}")
                return
            if isinstance(e.place, A.Index):
                recv = self.gen_expr(e.place.recv)
                idx = self.gen_expr(e.place.index)
                self.emit(f"_rp_set_index({recv}, {idx}, {val}, {self.loc(e.place)})")
            else:
                place = self.gen_place(e.place)
                self.emit(f"{place} = {val}")
        elif isinstance(e, (A.IfExpr, A.IfLetExpr)):
            self.gen_if_into(e, None)
        elif isinstance(e, A.MatchExpr):
            self.gen_match(e, None)
        elif isinstance(e, A.BlockExpr):
            self.gen_block(e.block, "void")
        elif isinstance(e, (A.Return, A.Break, A.Continue)):
            self.gen_stmt(e)
        elif (isinstance(e, A.MethodCall) and getattr(e, "call_kind", None) != "method"
              and (e.name == "push_str" or getattr(e, "call_kind", None) == "str_push")):
            self.gen_push_str_stmt(e)
        else:
            text = self.gen_expr(e)
            if text:
                self.emit(text)

    def _is_struct_ty(self, ty):
        ty = base(ty)
        if is_ref(ty):
            ty = base(ty)
        head = type_head(ty)[0]
        return head in self.struct_py

    def gen_place(self, place):
        if isinstance(place, A.Ident):
            return self.lookup(place.name)
        if isinstance(place, A.Field):
            if place.name.isdigit():
                if self._is_struct_ty(getattr(place.recv, "ty", "")):
                    return f"{self.gen_expr(place.recv)}.f{place.name}"
                return f"{self.gen_expr(place.recv)}[{place.name}]"
            return f"{self.gen_expr(place.recv)}.{sanitize(place.name)}"
        if isinstance(place, A.Index):
            return f"{self.gen_expr(place.recv)}[{self.gen_expr(place.index)}]"
        raise CompileError("invalid assignment target", span=getattr(place, "span", None))

    def gen_push_str_stmt(self, e):
        target = self.gen_place(e.recv)
        arg = self.gen_expr(e.args[0])
        if isinstance(e.recv, A.Ident):
            self.emit(f"{target} += {arg}")
        else:
            self.emit(f"{target} = {target} + {arg}")

    def gen_for(self, s):
        self.push_scope()
        it = s.iter
        if isinstance(it, A.Range):
            a = self.gen_expr(it.start)
            b = self.gen_expr(it.end)
            if it.inclusive:
                rng = f"range({a}, ({b}) + 1)"
            else:
                rng = f"range({a}, {b})"
        else:
            rng = self.gen_expr(it)
            raw_it = it.expr if isinstance(it, A.Unary) and it.op in ("&", "&mut") else it
            it_ty = getattr(it, "ty", None) or getattr(raw_it, "ty", "")
            it_head = type_head(base(it_ty))[0]
            if it_head == "BTreeMap":
                rng = f"_rp_map_iter({rng}, sorted_keys=True)"
            elif it_head == "HashMap":
                rng = f"_rp_map_iter({rng}, sorted_keys=False)"
            elif it_head == "HashSet":
                rng = f"_rp_iter({rng})"
        if s.pat is None and is_scalar_mut_ref(getattr(s, "elem_ty", "")) and not isinstance(it, A.Range):
            seq = self.fresh("seq")
            idx = self.fresh("idx")
            target = self.declare(s.var)
            self.emit(f"{seq} = {rng}")
            self.emit(f"for {idx} in range(len({seq})):")
            self.ind += 1
            self.emit(f"{target} = [{seq}[{idx}]]")
            self.emit("try:")
            self.ind += 1
            self.loop_depths.append(len(self.drop_scopes))
            self.gen_block(s.body, "void")
            self.loop_depths.pop()
            self.ind -= 1
            self.emit("finally:")
            self.ind += 1
            self.emit(f"{seq}[{idx}] = {target}[0]")
            self.ind -= 1
            self.ind -= 1
            self.pop_scope()
            return
        if s.pat is not None:
            target = self.py_target(s.pat, declare=True)
        else:
            target = self.declare(s.var)
        self.emit(f"for {target} in {rng}:")
        self.ind += 1
        if s.pat is None and self.needs_cp(getattr(s, "elem_ty", "")):
            self.emit(f"{target} = _rp_cp({target})")
        self.loop_depths.append(len(self.drop_scopes))
        self.gen_block(s.body, "void")
        self.loop_depths.pop()
        self.ind -= 1
        self.pop_scope()

    def py_target(self, pat, declare=False):
        """Python target/unpacking expression for a simple pattern."""
        if isinstance(pat, A.PatRef):
            return self.py_target(pat.sub, declare)
        if isinstance(pat, A.PatWild):
            return self.fresh("discard")
        if isinstance(pat, (A.PatIdent, A.PatAt)):
            return self.declare(pat.name) if declare else self.lookup(pat.name)
        if isinstance(pat, A.PatTuple):
            parts = [self.py_target(p, declare) for p in pat.items]
            if len(parts) == 1:
                return f"({parts[0]},)"
            return "(" + ", ".join(parts) + ")"
        raise CompileError(
            "this pattern is not supported in a binding position in this compiler",
            span=getattr(pat, "span", None))

    # ------------------------------------------------------- if / if let
    def gen_if_into(self, e, target):
        """Lower `if` / `if let`. With target=None the branches are statements;
        with a target, each branch's tail expression is assigned to it."""
        if isinstance(e, A.IfLetExpr):
            tmp = self.fresh("iflet")
            val = self.gen_expr(e.value)
            self.emit(f"{tmp} = {val}")
            cond, binds = self.gen_pattern(e.pattern, tmp)
            self.emit(f"if {cond}:")
            self.ind += 1
            self.push_scope()
            for name, acc, bty in binds:
                pyn = self.declare(name)
                self.emit(f"{pyn} = {self._bind_rhs(acc, bty)}")
            self._gen_branch(e.then, target)
            self.pop_scope()
            self.ind -= 1
        else:
            cond = self.gen_expr(e.cond)
            self.emit(f"if {cond}:")
            self.ind += 1
            self._gen_branch(e.then, target)
            self.ind -= 1
        self._gen_else_into(e.els, target)

    def _gen_branch(self, block, target):
        if target is None:
            self.gen_block(block, "void")
        else:
            self.gen_block_into(block, target)

    def _gen_else_into(self, els, target):
        if els is None:
            return
        self.emit("else:")
        self.ind += 1
        if (isinstance(els, A.Block) and not els.stmts
                and isinstance(els.tail, (A.IfExpr, A.IfLetExpr))):
            self.gen_if_into(els.tail, target)
        else:
            self._gen_branch(els, target)
        self.ind -= 1

    # --------------------------------------------------------------- match
    def gen_match(self, e, target=None):
        tmp = self.fresh("m")
        val = self.gen_expr(e.scrut)
        self.emit(f"{tmp} = {val}")
        first = True
        for arm in e.arms:
            cond, binds = self.gen_pattern(arm.pattern, tmp)
            if arm.guard is not None:
                # guard sees the bindings as inline accessor expressions, so it
                # can live in the same `if cond and guard:` as the pattern
                self.push_scope()
                try:
                    for name, acc, _bty in binds:
                        self.scopes[-1][name] = acc
                    g = self.gen_expr(arm.guard)
                finally:
                    self.pop_scope()
                cond = f"({cond}) and ({g})"
            kw = "if" if first else "elif"
            first = False
            self.emit(f"{kw} {cond}:")
            self.ind += 1
            self.push_scope()
            start = len(self.lines)
            try:
                for name, acc, bty in binds:
                    pyn = self.declare(name)
                    self.emit(f"{pyn} = {self._bind_rhs(acc, bty)}")
                for st in arm.body.stmts:
                    self.gen_stmt(st)
                if arm.body.tail is not None:
                    if isinstance(arm.body.tail, (A.Break, A.Continue, A.Return)):
                        self.gen_stmt(arm.body.tail)
                    elif target is not None:
                        v = self.gen_expr(arm.body.tail)
                        self.emit(f"{target} = {v}")
                    else:
                        self.gen_expr_stmt(arm.body.tail)
                if len(self.lines) == start:
                    self.emit("pass")
            finally:
                self.pop_scope()
            self.ind -= 1

    def _bind_rhs(self, acc, bty):
        if is_ref(bty or ""):
            return acc
        return f"_rp_cp({acc})" if self.needs_cp(bty) else acc

    def gen_pattern(self, pat, tmp):
        """Return (python_condition, [(name, accessor_expression, type), ...])."""
        if isinstance(pat, A.PatRef):
            return self.gen_pattern(pat.sub, tmp)
        if isinstance(pat, A.PatWild):
            return "True", []
        if isinstance(pat, A.PatIdent):
            subpat = getattr(pat, "subpat", None)
            if subpat is not None:
                cond, binds = self.gen_pattern(subpat, tmp)
                return cond, [(pat.name, tmp, getattr(pat, "bound_ty", ""))] + binds
            return "True", [(pat.name, tmp, getattr(pat, "bound_ty", ""))]
        if isinstance(pat, A.PatAt):
            cond, binds = self.gen_pattern(pat.sub, tmp)
            return cond, [(pat.name, tmp, getattr(pat, "bound_ty", ""))] + binds
        if isinstance(pat, A.PatTuple):
            conds, binds = [], []
            for i, sub in enumerate(pat.items):
                c, b = self.gen_pattern(sub, f"{tmp}[{i}]")
                conds.append(c)
                binds.extend(b)
            return (" and ".join(conds) if conds else "True"), binds
        if isinstance(pat, A.PatOr):
            conds, binds = [], None
            for alt in pat.alts:
                c, b = self.gen_pattern(alt, tmp)
                conds.append(f"({c})")
                if binds is None:
                    binds = b
            return " or ".join(conds), binds
        if isinstance(pat, A.PatLit):
            return f"({tmp} == {self._lit(pat)})", []
        if isinstance(pat, A.PatPath):
            parts = pat.parts
            subs = pat.sub
            if parts == ["None"]:
                return f"({tmp} is None)", []
            if parts == ["Some"]:
                cls, slots = "_RpSome", ["value"]
            elif parts == ["Ok"]:
                cls, slots = "_RpOk", ["value"]
            elif parts == ["Err"]:
                cls, slots = "_RpErr", ["value"]
            else:
                cls = self.variant_cls[(parts[0], parts[1])]
                slots = [f"f{i}" for i in range(len(subs))]
            conds = [f"isinstance({tmp}, {cls})"]
            binds = []
            for sub, slot in zip(subs, slots):
                c, b = self.gen_pattern(sub, f"{tmp}.{slot}")
                if c != "True":
                    conds.append(c)
                binds.extend(b)
            return " and ".join(conds), binds
        raise CompileError(f"internal codegen error: unhandled pattern {type(pat).__name__}")

    @staticmethod
    def _lit(pat):
        if pat.kind == "int":
            return str(pat.value)
        if pat.kind in ("str", "char"):
            return repr(pat.value)
        return "True" if pat.value else "False"

    # --------------------------------------------------------- expressions
    def gen_expr(self, e):
        if isinstance(e, A.IntLit):
            return str(e.value)
        if isinstance(e, A.FloatLit):
            return repr(e.value)
        if isinstance(e, A.StrLit):
            return repr(e.value)
        if isinstance(e, A.CharLit):
            return f"_RpChar({e.value!r})"
        if isinstance(e, A.BoolLit):
            return "True" if e.value else "False"
        if isinstance(e, A.Ident):
            if e.name == "None":
                return "None"
            builtin_ctors = {"Some": "_RpSome", "Ok": "_RpOk", "Err": "_RpErr"}
            if e.name in builtin_ctors and getattr(e, "fn_item_kind", None) == "builtin_ctor":
                return builtin_ctors[e.name]
            if getattr(e, "fn_item_kind", None) == "tuple_struct" and e.name in self.struct_py:
                return self.struct_py[e.name]
            if e.name in self.glob_variant_cls and not any(e.name in s for s in self.scopes):
                vcls = self.glob_variant_cls[e.name]
                if getattr(e, "fn_item_kind", None) == "variant":
                    return vcls
                return f"{vcls}()"
            if e.name in self.fn_py and not any(e.name in s for s in self.scopes):
                return self.fn_py[e.name]
            if e.name in self.consts:
                return repr(self.consts[e.name])
            if _is_mut_mut_ref(getattr(e, "ty", "")):
                return f"{self.lookup(e.name)}[0]"
            if is_scalar_mut_ref(getattr(e, "ty", "")):
                return f"{self.lookup(e.name)}[0]"
            return self.lookup(e.name)
        if isinstance(e, A.Path):
            parts = e.parts
            if len(parts) == 2 and (parts[0], parts[1]) in self.variant_cls:
                cls_name = self.variant_cls[(parts[0], parts[1])]
                if getattr(e, "fn_item_kind", None) == "variant":
                    return cls_name
                return f"{cls_name}()"
            raise CompileError(f"internal codegen error: unhandled path `{'::'.join(parts)}`")
        if isinstance(e, A.Cast):
            return self.gen_cast(e)
        if isinstance(e, A.Unary):
            inner = self.gen_expr(e.expr)
            if e.op == "-":
                ety = base(getattr(e.expr, "ty", ""))
                if ety in _INT_SPEC and not isinstance(e.expr, A.IntLit):
                    bits, sg = _int_code(ety)
                    return f"_rp_ineg_w({inner}, {bits}, {sg}, {self.loc(e)})"
                return f"(-{inner})"
            if e.op == "!":
                ety = base(getattr(e.expr, "ty", ""))
                if ety in _INT_SPEC:
                    bits, sg = _int_code(ety)
                    return f"_rp_inot_w({inner}, {bits}, {sg})"
                return f"(not {inner})"
            if e.op == "&mut":
                if isinstance(e.expr, A.Ident):
                    ity = getattr(e.expr, "ty", "")
                    if is_scalar_mut_ref(ity):
                        return self.lookup(e.expr.name)  # reborrow shares the box
                if _is_mut_mut_ref(getattr(e, "ty", "")):
                    return f"[{inner}]"
            if e.op in ("&", "&mut", "*"):
                return inner
            raise CompileError(f"internal codegen error: unary `{e.op}`")
        if isinstance(e, A.Binary):
            return self.gen_binary(e)
        if isinstance(e, A.Call):
            return self.gen_call(e)
        if isinstance(e, A.MethodCall):
            return self.gen_method(e)
        if isinstance(e, A.Field):
            if e.name.isdigit():
                if self._is_struct_ty(getattr(e.recv, "ty", "")):
                    return f"{self.gen_expr(e.recv)}.f{e.name}"
                return f"{self.gen_expr(e.recv)}[{e.name}]"
            return f"{self.gen_expr(e.recv)}.{sanitize(e.name)}"
        if isinstance(e, A.Index):
            if isinstance(e.index, A.Range):
                return self.gen_slice(e)
            return f"_rp_index({self.gen_expr(e.recv)}, {self.gen_expr(e.index)}, {self.loc(e)})"
        if isinstance(e, A.Range):
            start = self.gen_expr(e.start) if e.start is not None else "None"
            end = self.gen_expr(e.end) if e.end is not None else "None"
            return f"_rp_range({start}, {end}, {'True' if e.inclusive else 'False'})"
        if isinstance(e, A.Macro):
            return self.gen_macro(e)
        if isinstance(e, A.WriteMacro):
            return self.gen_write_macro(e)
        if isinstance(e, A.StructLit):
            cls = self.struct_py[e.name]
            if not e.fields:
                return f"{cls}()"
            parts = [f"{sanitize(f)}={self.gen_typed_value(v)}" for f, v in e.fields]
            return f"{cls}({', '.join(parts)})"
        if isinstance(e, (A.IfExpr, A.IfLetExpr)):
            tmp = self.fresh("v")
            self.emit(f"{tmp} = None")
            self.gen_if_into(e, tmp)
            return tmp
        if isinstance(e, A.MatchExpr):
            tmp = self.fresh("v")
            self.emit(f"{tmp} = None")
            self.gen_match(e, tmp)
            return tmp
        if isinstance(e, A.BlockExpr):
            tmp = self.fresh("v")
            self.emit(f"{tmp} = None")
            self.gen_block_into(e.block, tmp)
            return tmp
        if isinstance(e, A.TryExpr):
            return self.gen_try(e)
        if isinstance(e, A.TupleLit):
            if not e.items:
                return "None"
            parts = [self.gen_expr(x) for x in e.items]
            if len(parts) == 1:
                return f"({parts[0]},)"
            return "(" + ", ".join(parts) + ")"
        if isinstance(e, A.ArrayLit):
            if e.repeat:
                tmp = self.fresh("arr")
                self.emit(f"{tmp} = {self.gen_expr(e.items[0])}")
                cnt = self.gen_expr(e.items[1])
                return f"[_rp_cp({tmp}) for _ in range({cnt})]"
            return "[" + ", ".join(self.gen_typed_value(x) for x in e.items) + "]"
        if isinstance(e, A.Assign):
            raise CompileError("assignment is not an expression here (it's a statement, like Rust)", span=e.span)
        if isinstance(e, A.Closure):
            return self.gen_closure(e)
        raise CompileError(f"internal codegen error: unhandled expression {type(e).__name__}",
                           span=getattr(e, "span", None))

    def gen_closure(self, e):
        """Lower a closure to a nested Python `def` emitted before the current
        statement and return its name. Captured outer variables are tracked so
        `move` closures snapshot them (default args) and mutating closures get
        a `nonlocal` declaration."""
        name = self.fresh("closure")
        self.push_scope()
        base_depth = len(self.scopes) - 1
        self._closure_bases.append(base_depth)
        self._closure_caps.append(set())
        header_idx = len(self.lines)
        def_indent = self.ind
        self.lines.append("" + "    " * def_indent + f"def {name}():")
        self.ind += 1
        params = []
        binds = []
        try:
            for i, p in enumerate(e.params):
                if p.pat is not None:
                    pyn = self.fresh(f"arg{i}")
                    params.append(pyn)
                    binds.append((p.pat, pyn))
                else:
                    params.append(self.declare(p.name))
            for pat, pyn in binds:
                target = self.py_target(pat, declare=True)
                self.emit(f"{target} = {pyn}")
            ret_ty = getattr(e, "ret_ty", "()")
            self.ret_stack.append(ret_ty)
            try:
                if isinstance(e.body, A.BlockExpr):
                    self.gen_block(e.body.block, "return")
                elif ret_ty == "()":
                    self.gen_expr_stmt(e.body)
                elif isinstance(e.body, A.Closure):
                    inner = self.gen_closure(e.body)
                    self.emit(f"return {inner}")
                else:
                    self.emit(f"return {self.gen_typed_value(e.body)}")
            finally:
                self.ret_stack.pop()
            caps = self._closure_caps.pop()
            self._closure_bases.pop()
            final_params = list(params)
            if getattr(e, "move", False):
                for pyn in sorted(caps):
                    if pyn not in final_params:
                        final_params.append(f"{pyn}={pyn}")
            self.lines[header_idx] = (
                "    " * def_indent + f"def {name}({', '.join(final_params)}):"
            )
            if caps and not getattr(e, "move", False):
                self.lines.insert(
                    header_idx + 1,
                    "    " * (def_indent + 1) + "nonlocal " + ", ".join(sorted(caps)),
                )
            self.ind -= 1
        finally:
            while self._closure_bases and len(self._closure_bases) > len(self._closure_caps):
                self._closure_bases.pop()
            self.pop_scope()
        return name

    def gen_slice(self, e):
        rng = e.index
        recv = self.gen_expr(e.recv)
        start = self.gen_expr(rng.start) if rng.start is not None else "None"
        end = self.gen_expr(rng.end) if rng.end is not None else "None"
        incl = "True" if rng.inclusive else "False"
        helper = "_rp_slice_str" if getattr(e, "slice_kind", "vec") == "str" else "_rp_slice"
        return f"{helper}({recv}, {start}, {end}, {incl}, {self.loc(e)})"

    def gen_try(self, e):
        tmp = self.fresh("try")
        val = self.gen_expr(e.expr)
        self.emit(f"{tmp} = {val}")
        kind = getattr(e, "try_kind", "option")
        if kind == "option":
            self.emit(f"if {tmp} is None:")
            self.ind += 1
            self.emit("return None")
            self.ind -= 1
        else:
            conv = getattr(e, "try_conv", None)
            if conv is not None:
                src = getattr(e, "try_src", None)
                dst = getattr(e, "try_dst", None)
                val = f"{tmp}.value"
                if conv == "impl":
                    pyfn = self.from_conv_py.get((src, dst))
                    if pyfn is None:
                        raise CompileError(
                            f"internal codegen error: missing From<{src}> for {dst}",
                            span=getattr(e, "span", None))
                    cval = f"{pyfn}({val})"
                elif conv == "to_string":
                    cval = f"_rp_to_string({val})"
                else:
                    cval = val
                self.emit(f"if isinstance({tmp}, _RpErr):")
                self.ind += 1
                self.emit(f"return _RpErr({cval})")
                self.ind -= 1
            else:
                self.emit(f"if isinstance({tmp}, _RpErr):")
                self.ind += 1
                self.emit(f"return {tmp}")
                self.ind -= 1
        return f"{tmp}.value"

    def gen_cast(self, e):
        src = base(getattr(e.expr, "ty", ""))
        dst = e.ty
        inner = self.gen_expr(e.expr)
        if dst in _INT_SPEC:
            bits, signed = _INT_SPEC[dst]
            sg = "True" if signed else "False"
            if src in _FLOAT_PRIMS:
                return f"_rp_f2i({inner}, {bits}, {sg})"
            if src == "bool":
                val = f"(1 if {inner} else 0)"
            elif src == "char":
                val = f"ord({inner})"
            else:
                val = inner
            return f"_rp_wrap_int({val}, {bits}, {sg})"
        if dst == "f32":
            return f"_rp_f32(float({inner}))"
        if dst == "f64":
            if src in _INT_SPEC:
                return f"float({inner})"
            return inner
        if dst == "char":
            if src in _INT_SPEC:
                return f"_rp_u32_to_char(int({inner}))"
            return inner
        return inner

    def gen_binary(self, e):
        op = e.op
        left = self.gen_expr(e.left)
        right = self.gen_expr(e.right)
        if op == "&&":
            return f"({left} and {right})"
        if op == "||":
            return f"({left} or {right})"
        lt = base(getattr(e.left, "ty", ""))
        if lt in _INT_SPEC:
            if op in ("+", "-", "*", "/", "%", "<<", ">>"):
                return _int_op_expr(op, left, right, lt, self.loc(e))
        if lt in _FLOAT_PRIMS:
            if op == "/":
                return f"_rp_fdiv({left}, {right})"
            if op == "%":
                return f"_rp_fmod({left}, {right})"
        return f"({left} {op} {right})"

    def _gen_args(self, arg_nodes):
        """Generate call arguments. A `&mut x` argument where `x` is itself a
        reference (`&mut &mut [T]`) is passed in a one-element box, and the
        caller's variable is written back from the box after the call."""
        exprs = []
        writebacks = []
        for a in arg_nodes:
            if (isinstance(a, A.Unary) and a.op == "&mut" and isinstance(a.expr, A.Ident)):
                var = a.expr.name
                vty = getattr(a.expr, "ty", "")
                if is_scalar_mut_ref(vty):
                    # reborrow of an existing scalar box: share it directly
                    exprs.append(self.lookup(var))
                    continue
                if base(vty) in _SCALAR_PRIMS:
                    # `&mut x` on a plain scalar local: box it and write back
                    box = self.fresh("box")
                    self.emit(f"{box} = [{self.lookup(var)}]")
                    exprs.append(box)
                    writebacks.append((var, box))
                    continue
                if _is_mut_mut_ref(getattr(a, "ty", "")):
                    box = self.fresh("box")
                    self.emit(f"{box} = [{self.lookup(var)}]")
                    exprs.append(box)
                    writebacks.append((var, box))
                    continue
            exprs.append(self.gen_typed_value(a))
        return ", ".join(exprs), writebacks

    def _swap_target(self, node):
        if isinstance(node, A.Unary) and node.op == "&mut":
            node = node.expr
        if isinstance(node, A.Ident) and (
            is_scalar_mut_ref(getattr(node, "ty", ""))
            or _is_mut_mut_ref(getattr(node, "ty", ""))
        ):
            return f"{self.lookup(node.name)}[0]"
        return self.gen_place(node)

    def _gen_mem_swap(self, e):
        p0 = self._swap_target(e.args[0])
        p1 = self._swap_target(e.args[1])
        tmp = self.fresh("swp")
        self.emit(f"{tmp} = {p0}")
        self.emit(f"{p0} = {p1}")
        self.emit(f"{p1} = {tmp}")
        return "None"

    def _box_mut_string_arg(self, node):
        """Box a `&mut String` local as `[val]` and return `(expr, writebacks)`."""
        if (isinstance(node, A.Unary) and node.op == "&mut"
                and isinstance(node.expr, A.Ident)):
            ity = getattr(node.expr, "ty", "")
            if not is_mut_ref(ity) and base(ity) == "String":
                var = node.expr.name
                box = self.fresh("box")
                self.emit(f"{box} = [{self.lookup(var)}]")
                return box, [(var, box)]
        return self.gen_expr(node), []

    def _apply_writebacks(self, call, writebacks):
        if not writebacks:
            return call
        res = self.fresh("res")
        parts = [f"({res} := {call})"]
        for var, box in writebacks:
            parts.append(f"({self.lookup(var)} := {box}[0])")
        parts.append(res)
        return "(" + ", ".join(parts) + ")[-1]"

    def gen_call(self, e):
        kind = getattr(e, "call_kind", None)
        if kind == "fn":
            args_s, wb = self._gen_args(e.args)
            return self._apply_writebacks(f"{self.fn_py[e.callee.name]}({args_s})", wb)
        if kind == "args_os":
            return "_rp_args_os()"
        if kind == "mem_drop":
            arg = e.args[0]
            code = self.gen_typed_value(arg)
            if isinstance(arg, A.Ident) and self.needs_drop(getattr(arg, "ty", "")):
                tmp = self.fresh("dropv")
                self.emit(f"{tmp} = {code}")
                try:
                    self.emit(f"{self.lookup(arg.name)} = None")
                except CompileError:
                    pass
                return f"_rp_drop({tmp})"
            return f"_rp_drop({code})"
        if kind == "mem_replace":
            a0 = e.args[0]
            if isinstance(a0, A.Ident) and _is_mut_mut_ref(getattr(a0, "ty", "")):
                box = self.lookup(a0.name)
            else:
                box = self.gen_expr(a0)
            return f"_rp_mem_replace({box}, {self.gen_typed_value(e.args[1])})"
        if kind == "mem_swap":
            return self._gen_mem_swap(e)
        args = ", ".join(self.gen_typed_value(a) for a in e.args)
        if kind == "tuple_struct":
            return f"{self.struct_py[e.callee.name]}({args})"
        if kind == "some":
            return f"_RpSome({args})"
        if kind == "ok":
            return f"_RpOk({args})"
        if kind == "err":
            return f"_RpErr({args})"
        if kind == "string_from":
            return f"_rp_to_string({args})"
        if kind == "char_from_u32":
            return f"_rp_char_from_u32({args})"
        if kind == "char_from_digit":
            return f"_rp_char_from_digit({args})"
        if kind == "string_new":
            return '""'
        if kind == "iter_once":
            return f"_rp_iter_once({args})"
        if kind == "file_open":
            return f"_rp_file_open({args}, {self.loc(e)})"
        if kind == "from_utf8":
            return f"_rp_from_utf8({args}, {self.loc(e)})"
        if kind == "io_flush":
            return "_rp_io_flush()"
        if kind == "stderr":
            return "_rp_stderr()"
        if kind == "stdout":
            return "_rp_stdout()"
        if kind == "stdin":
            return "_rp_stdin()"
        if kind == "process_exit":
            return f"_rp_process_exit({args})"
        if kind == "env_args":
            return "_rp_iter(_rp_env_args())"
        if kind in ("btreemap_new", "hashmap_new"):
            return "{}"
        if kind == "hashset_new":
            return "set()"
        if kind in ("box_new", "box_into_inner"):
            return args
        if kind == "vec_new":
            return "[]"
        if kind == "enum_variant":
            if isinstance(e.callee, A.Path):
                parts = e.callee.parts
                if len(parts) == 2:
                    return f"{self.variant_cls[(parts[0], parts[1])]}({args})"
                return f"{self.glob_variant_cls[parts[0]]}({args})"
            return f"{self.glob_variant_cls[e.callee.name]}({args})"
        if kind == "assoc":
            parts = e.callee.parts
            return f"{self.assoc_py[(parts[0], parts[1])]}({args})"
        if kind == "closure_call":
            return f"{self.lookup(e.callee.name)}({args})"
        if kind == "builtin_fn":
            return f"{e.builtin_fn}({args})"
        if kind == "vec_from":
            return f"_rp_vec_from({args})"
        raise CompileError(f"internal codegen error: unknown call kind {kind!r}",
                           span=getattr(e, "span", None))

    def gen_method(self, e):
        args = ", ".join(self.gen_typed_value(a) for a in e.args)
        if getattr(e, "call_kind", None) == "trait_method":
            recv = self.gen_expr(e.recv)
            if getattr(e, "recv_copy", False):
                recv = f"_rp_cp({recv})"
            return f"{recv}.{trait_attr(e.trait_name, e.name)}({args})"
        if getattr(e, "call_kind", None) == "method":
            recv = self.gen_expr(e.recv)
            if getattr(e, "recv_copy", False):
                recv = f"_rp_cp({recv})"
            attr = self.method_attr.get(
                (getattr(e, "method_target", None), e.name), sanitize(e.name))
            return f"{recv}.{attr}({args})"
        name = e.name
        rcv = lambda: self.gen_expr(e.recv)
        if name == "push":
            return f"{rcv()}.append({args})"
        if name == "pop":
            return f"_rp_vec_pop({rcv()})"
        if name == "len":
            if base(getattr(e.recv, "ty", "")) in ("str", "String"):
                return f"len({rcv()}.encode('utf-8'))"
            return f"len({rcv()})"
        if name == "get" and type_head(base(getattr(e.recv, "ty", "")))[0] in ("BTreeMap", "HashMap"):
            return f"_rp_map_get({rcv()}, {args})"
        if name == "is_empty":
            return f"(len({rcv()}) == 0)"
        if name == "clear":
            return f"{rcv()}.clear()"
        if name == "clone":
            return f"_rp_clone({rcv()})"
        if name == "to_string":
            return f"_rp_to_string({rcv()})"
        if name == "repeat":
            return f"_rp_repeat({rcv()}, {args})"
        if name == "is_ascii_digit":
            return f"_rp_is_ascii_digit({rcv()})"
        if name in ("is_alphabetic", "is_alphanumeric", "is_numeric", "is_uppercase", "is_lowercase"):
            return f"_rp_char_{name}({rcv()})"
        if name == "to_digit":
            return f"_rp_to_digit({rcv()}, {args})"
        if name == "chars":
            return f"_rp_chars({rcv()})"
        if name == "as_bytes":
            return f"_rp_as_bytes({rcv()})"
        if name == "bytes":
            return f"_rp_bytes_iter({rcv()})"
        if name == "char_indices":
            return f"_rp_char_indices({rcv()})"
        if name in ("find", "rfind"):
            return f"_rp_{name}({rcv()}, {args})"
        if name == "is_ascii":
            return f"_rp_char_is_ascii({rcv()})"
        if name == "is_ascii_alphabetic":
            return f"_rp_char_is_ascii_alpha({rcv()})"
        if name == "is_ascii_alphanumeric":
            return f"_rp_char_is_ascii_alnum({rcv()})"
        if name == "is_ascii_uppercase":
            return f"_rp_char_is_ascii_upper({rcv()})"
        if name == "is_ascii_lowercase":
            return f"_rp_char_is_ascii_lower({rcv()})"
        if name == "is_ascii_hexdigit":
            return f"_rp_char_is_ascii_hex({rcv()})"
        if name == "is_ascii_whitespace":
            return f"_rp_char_is_ascii_ws({rcv()})"
        if name == "is_ascii_punctuation":
            return f"_rp_char_is_ascii_punct({rcv()})"
        if name in ("len_utf8", "len_utf16"):
            return f"_rp_char_{name}({rcv()})"
        if name == "is_whitespace":
            return f"_rp_char_is_whitespace({rcv()})"
        if name == "is_control":
            return f"_rp_char_is_control({rcv()})"
        if name in ("iter", "into_iter", "iter_mut"):
            recv_head = type_head(base(getattr(e.recv, "ty", "")))[0]
            if recv_head == "BTreeMap":
                return f"_rp_map_iter({rcv()}, sorted_keys=True)"
            if recv_head == "HashMap":
                return f"_rp_map_iter({rcv()}, sorted_keys=False)"
            return f"_rp_iter({rcv()})"
        if name == "raw_os_error":
            return f"{rcv()}.raw_os_error()"
        if name == "flush":
            return f"_rp_flush({rcv()})"
        if name == "split_at_mut":
            return f"_rp_split_at_mut({rcv()}, {args}, {self.loc(e)})"
        if name == "to_vec":
            return f"_rp_to_vec({rcv()})"
        if name == "read_to_end":
            return f"_rp_file_read_to_end({rcv()}, {args}, {self.loc(e)})"
        if name == "read_to_string":
            arg_s, wb = self._box_mut_string_arg(e.args[0])
            return self._apply_writebacks(f"_rp_file_read_to_string({rcv()}, {arg_s})", wb)
        if name == "read_line":
            arg_s, wb = self._box_mut_string_arg(e.args[0])
            return self._apply_writebacks(f"_rp_read_line({rcv()}, {arg_s})", wb)
        if name == "sort_unstable":
            return f"{rcv()}.sort()"
        if name == "sort_unstable_by_key":
            return f"{rcv()}.sort(key={args})"
        if name == "entry":
            return f"_rp_entry({rcv()}, {args})"
        if name in ("or_insert", "or_insert_with", "and_modify"):
            return f"{rcv()}.{name}({args})"
        if name == "dedup":
            return f"_rp_vec_dedup({rcv()})"
        if name == "drain":
            if len(e.args) == 1 and isinstance(e.args[0], A.Range):
                r = e.args[0]
                s = self.gen_expr(r.start) if r.start is not None else "None"
                en = self.gen_expr(r.end) if r.end is not None else "None"
                if r.inclusive and r.end is not None:
                    en = f"({en}) + 1"
                return f"_rp_vec_drain({rcv()}, {s}, {en}, {self.loc(e)})"
            return f"_rp_vec_drain({rcv()}, None, None, {self.loc(e)})"
        if name == "extend":
            return f"_rp_vec_extend({rcv()}, {args})"
        if name == "insert" and type_head(base(getattr(e.recv, "ty", "")))[0] == "HashSet":
            return f"_rp_set_insert({rcv()}, {args})"
        if name == "join":
            return f"_rp_join({rcv()}, {args})"
        if name == "and_then":
            return f"_rp_and_then({rcv()}, {args})"
        if name == "ok":
            return f"_rp_result_ok({rcv()})"
        if name == "ok_or":
            return f"_rp_option_ok_or({rcv()}, {args})"
        if name == "unwrap_or_else":
            recv_head = type_head(base(getattr(e.recv, "ty", "")))[0]
            if recv_head == "Result":
                return f"_rp_result_unwrap_or_else({rcv()}, {args})"
            return f"_rp_option_unwrap_or_else({rcv()}, {args})"
        if name == "into_string":
            return f"_rp_into_string({rcv()})"
        if name == "into_inner":
            return rcv()
        if name in ("wrapping_add", "wrapping_sub", "wrapping_mul"):
            op = {"wrapping_add": "+", "wrapping_sub": "-", "wrapping_mul": "*"}[name]
            bits, signed = _INT_PARSE_SPEC.get(base(getattr(e.recv, "ty", "")), (64, True))
            return f"_rp_wrap_int(({rcv()}) {op} ({args}), {bits}, {'True' if signed else 'False'})"
        if name in ("saturating_add", "saturating_sub", "saturating_mul", "saturating_neg"):
            fam = name.split("_", 1)[1]
            bits, signed = _INT_PARSE_SPEC.get(base(getattr(e.recv, "ty", "")), (64, True))
            sg = "True" if signed else "False"
            if fam == "neg":
                return f"_rp_saturating_int({rcv()}, 0, {bits}, {sg}, 'neg')"
            return f"_rp_saturating_int({rcv()}, {args}, {bits}, {sg}, '{fam}')"
        if name.startswith("checked_") and name.split("_", 1)[1] in ("add", "sub", "mul", "div", "rem", "neg"):
            fam = name.split("_", 1)[1]
            bits, signed = _INT_PARSE_SPEC.get(base(getattr(e.recv, "ty", "")), (64, True))
            sg = "True" if signed else "False"
            if fam == "neg":
                return f"_rp_checked_int({rcv()}, 0, {bits}, {sg}, 'neg')"
            return f"_rp_checked_int({rcv()}, {args}, {bits}, {sg}, '{fam}')"
        if name.startswith("overflowing_") and name.split("_", 1)[1] in ("add", "sub", "mul", "div", "rem", "neg"):
            fam = name.split("_", 1)[1]
            bits, signed = _INT_PARSE_SPEC.get(base(getattr(e.recv, "ty", "")), (64, True))
            sg = "True" if signed else "False"
            if fam == "neg":
                return f"_rp_overflowing_int({rcv()}, 0, {bits}, {sg}, 'neg')"
            return f"_rp_overflowing_int({rcv()}, {args}, {bits}, {sg}, '{fam}')"
        if name == "wrapping_neg":
            bits, signed = _INT_PARSE_SPEC.get(base(getattr(e.recv, "ty", "")), (64, True))
            return f"_rp_wrap_int(-({rcv()}), {bits}, {'True' if signed else 'False'})"
        if name == "nth":
            return f"_rp_nth({rcv()}, {args}, {self.loc(e)})"
        if name == "next":
            return f"_rp_next({rcv()}, {self.loc(e)})"
        if name == "unwrap":
            return f"_rp_unwrap({rcv()}, {self.loc(e)})"
        if name == "expect":
            return f"_rp_expect({rcv()}, {args}, {self.loc(e)})"
        if name == "unwrap_or":
            return f"_rp_unwrap_or({rcv()}, {args})"
        if name == "is_some":
            return f"isinstance({rcv()}, _RpSome)"
        if name == "is_none":
            return f"({rcv()} is None)"
        if name == "is_ok":
            return f"isinstance({rcv()}, _RpOk)"
        if name == "is_err":
            return f"isinstance({rcv()}, _RpErr)"
        if name == "push_str" or getattr(e, "call_kind", None) == "str_push":
            target = self.gen_place(e.recv)
            return f"({target} + {args})"
        if name == "sqrt":
            return f"_rp_fsqrt({rcv()})"
        if name == "abs":
            if base(getattr(e.recv, "ty", "")) in _INT_SPEC:
                return f"_rp_iabs({rcv()}, {self.loc(e)})"
            return f"_rp_fabs({rcv()})"
        if name == "pow":
            return f"_rp_ipow({rcv()}, {args}, {self.loc(e)})"
        if name in ("min", "max") and base(getattr(e.recv, "ty", "")) in _INT_SPEC:
            return f"{name}({rcv()}, {args})"
        if name == "floor":
            return f"_rp_math.floor({rcv()})"
        if name == "ceil":
            return f"_rp_math.ceil({rcv()})"
        if name == "round":
            return f"round({rcv()})"
        if name == "powi":
            return f"_rp_fpowi({rcv()}, {args})"
        if name == "trim":
            return f"{rcv()}.strip()"
        if name == "to_uppercase":
            return f"{rcv()}.upper()"
        if name == "to_lowercase":
            return f"{rcv()}.lower()"
        if name == "contains":
            if type_head(base(getattr(e.recv, "ty", "")))[0] == "HashSet":
                return f"_rp_set_contains({rcv()}, {args})"
            return f"_rp_contains({rcv()}, {args})"
        if name == "starts_with":
            return f"{rcv()}.startswith({args})"
        if name == "ends_with":
            return f"{rcv()}.endswith({args})"
        if name == "split":
            return f"_rp_split({rcv()}, {args}, {self.loc(e)})"
        if name == "matches":
            return f"_rp_matches({rcv()}, {args})"
        if name == "replace":
            return f"{rcv()}.replace({args})"
        if name == "parse":
            ty = base(getattr(e, "ty", ""))
            head, targs = type_head(ty)
            target = targs[0] if head == "Result" and targs else ""
            bits, signed = _INT_PARSE_SPEC.get(target, (64, True))
            return f"_rp_parse_int({rcv()}, {bits}, {'True' if signed else 'False'})"
        if name in ("all", "any", "last", "eq", "for_each"):
            suffix = f", {args}" if args else ""
            return f"_rp_iter_{name}({rcv()}{suffix})"
        adapters = {
            "map": "_rp_map", "filter": "_rp_filter", "filter_map": "_rp_filter_map",
            "fold": "_rp_fold", "enumerate": "_rp_enumerate",
            "sum": "_rp_sum", "collect": "_rp_collect", "count": "_rp_count",
            "take": "_rp_take", "skip": "_rp_skip", "rev": "_rp_rev",
            "chain": "_rp_chain", "scan": "_rp_scan", "zip": "_rp_zip",
        }
        if name == "collect" and getattr(e, "from_iter_fn", None):
            return f"{e.from_iter_fn}({rcv()})"
        if name in adapters:
            if name == "sum":
                suffix = f", {self.loc(e)}" if not args else f", {args}"
            else:
                suffix = f", {args}" if args else ""
            return f"{adapters[name]}({rcv()}{suffix})"
        raise CompileError(f"internal codegen error: unhandled method `{name}`",
                           span=getattr(e, "span", None))

    def _format_parts(self, fmt, explicit_nodes):
        """Build (python_format_string, [generated_arg_expr, ...]) for a Rust
        format string, expanding inline captures `{x}` to lookups."""
        parts = parse_format(fmt or "")
        explicit = [self.gen_expr(a) for a in explicit_nodes]
        out_fmt = []
        arg_list = []
        ei = 0
        for p in parts:
            if p[0] == "lit":
                out_fmt.append(p[1])
            else:
                _, name, spec = p
                out_fmt.append("{" + spec + "}")
                if name:
                    arg_list.append(self.lookup(name))
                else:
                    arg_list.append(explicit[ei])
                    ei += 1
        return "".join(out_fmt), arg_list

    def gen_write_macro(self, e):
        target, wb = self._box_mut_string_arg(e.target)
        fn = "_rp_writeln" if e.newline else "_rp_write"
        if e.fmt is None:
            return self._apply_writebacks(f"{fn}({target}, '')", wb)
        new_fmt, arg_list = self._format_parts(e.fmt, e.args)
        text = f"_rp_format({new_fmt!r}" + "".join(", " + a for a in arg_list) + ")"
        return self._apply_writebacks(f"{fn}({target}, {text})", wb)

    def gen_macro(self, e):
        n = e.name
        loc = self.loc(e)
        if n == "matches":
            val = self.gen_expr(e.args[0])
            tmp = self.fresh("mch")
            self.emit(f"{tmp} = {val}")
            cond, _binds = self.gen_pattern(e.args[1], tmp)
            return f"({cond})"
        if n in ("assert", "assert_eq", "assert_ne"):
            if n == "assert":
                cond = self.gen_expr(e.args[0])
                msg_nodes = e.args[1:]
                base_call = "_rp_assert(" + cond
            else:
                left = self.gen_expr(e.args[0])
                right = self.gen_expr(e.args[1])
                msg_nodes = e.args[2:]
                helper = "_rp_assert_eq" if n == "assert_eq" else "_rp_assert_ne"
                base_call = f"{helper}({left}, {right}"
            if e.fmt is None:
                return f"{base_call}, None, {loc})"
            new_fmt, arg_list = self._format_parts(e.fmt, msg_nodes)
            msg = f"_rp_format({new_fmt!r}" + "".join(", " + a for a in arg_list) + ")"
            return f"{base_call}, {msg}, {loc})"
        if n in ("println", "print", "eprintln", "eprint", "format", "panic", "unreachable"):
            if n in ("panic", "unreachable") and e.fmt is None:
                msg = "explicit panic" if n == "panic" else "internal error: entered unreachable code"
                return f"_rp_panic({msg!r}, {loc})"
            new_fmt, arg_list = self._format_parts(e.fmt, e.args)
            arg_suffix = "".join(", " + a for a in arg_list)
            if n == "println":
                if e.fmt is None:
                    return "_rp_println_raw()"
                return f"_rp_println({new_fmt!r}{arg_suffix})"
            if n == "print":
                return f"_rp_print({new_fmt!r}{arg_suffix})"
            if n == "eprintln":
                if e.fmt is None:
                    return "_rp_eprintln_raw()"
                return f"_rp_eprintln({new_fmt!r}{arg_suffix})"
            if n == "eprint":
                return f"_rp_eprint({new_fmt!r}{arg_suffix})"
            if n == "format":
                return f"_rp_format({new_fmt!r}{arg_suffix})"
            return f"_rp_panic(_rp_format({new_fmt!r}{arg_suffix}), {loc})"
        if n == "vec":
            if e.repeat:
                tmp = self.fresh("arr")
                self.emit(f"{tmp} = {self.gen_expr(e.args[0])}")
                cnt = self.gen_expr(e.args[1])
                return f"[_rp_cp({tmp}) for _ in range({cnt})]"
            return "[" + ", ".join(self.gen_typed_value(a) for a in e.args) + "]"
        raise CompileError(f"internal codegen error: unhandled macro `{n}!`",
                           span=getattr(e, "span", None))
