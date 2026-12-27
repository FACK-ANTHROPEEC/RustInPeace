"""Code generator: lowers a checked rustinpeace AST into a self-contained .py.

The output is what a "real" Rust compiler would call the binary: a Python file
under target/debug/<name>.py. CPython is the backend. (The only backend that
matters, obviously.)
"""
import builtins
import keyword
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass

from . import ast_nodes as A
from .checker import (
    array_parts, base, is_tuple, split_args, trait_attr, tuple_elems, type_head,
)
from .checker_types import slice_elem, subst_type
from .diagnostics import CompileError
from .const_eval import ConstRecord, ConstSome
from .comparison import PREDICATES, VARIANTS
from .drop_glue import DropGlue
from .places import place_of
from .runtime_source import link_runtime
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
    """Injective escape for Rust identifiers in Python source and slots."""
    if not name.isidentifier() or unicodedata.normalize("NFKC", name) != name:
        return "_rp_utf8_" + name.encode("utf-8").hex()
    if (keyword.iskeyword(name) or hasattr(builtins, name)
            or name.startswith(("__", "_rp_", "_RP_", "_Rp"))):
        return "_rp_user_" + name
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


def _boxed_ref(ty):
    if not ty or not is_mut_ref(ty):
        return False
    inner = base(ty)
    # String literals are represented as `str` in inferred containers.
    # Replacing a borrowed string (or any reference) must update the
    # containing slot rather than trying to mutate the referent.
    return (is_scalar_mut_ref(ty) or is_ref(inner) or is_tuple(inner)
            or type_head(inner)[0] in ("str", "String", "Option", "Result"))


@dataclass
class _Binding:
    node: object
    value: str
    source: str = ""
    storage: str = ""

    @property
    def ty(self):
        return getattr(self.node, "bound_ty", "")


class _Scope(dict):
    """Rust binding names to Python names, with storage information."""
    def __init__(self):
        super().__init__()
        self.cells = set()
        self.refs = set()
        self.allocated = set()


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
        self.release = False
        self.signed_widths = set()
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
        self.drop_scopes = []       # local storage -> owned type per lexical block
        self._closure_bases = []    # scope depth where each active closure starts
        self._closure_caps = []     # captured outer python names for each active closure
        self.loop_targets = []      # result of break expressions in each enclosing loop
        self.drops = DropGlue(program, hir)
        self.temporary_scopes = []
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
        self._globals = set()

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

    @staticmethod
    def field_name(name):
        return "f" + name if name.isdigit() else sanitize(name)

    def needs_drop(self, t):
        return self.drops.needs_drop(t)

    def needs_cp(self, t):
        """Does this static type contain a user type that derives `Copy`?"""
        t = (t or "").strip()
        if not t or is_ref(t):
            return False
        if t in self.copy_types:
            return True
        ap = array_parts(t)
        if ap is not None:
            # Python represents fixed arrays by mutable lists. Even arrays
            # of primitive Copy values need independent storage on transfer.
            return True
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
        code = self.gen_expr(e) if getattr(e, "coerce_shared", False) else self._raw_expr(e)
        # Literals already allocate new outer storage. Their elements have
        # been transferred individually, including nested arrays.
        if isinstance(e, (A.ArrayLit, A.TupleLit, A.ByteStrLit)):
            return code
        if isinstance(e, A.Ident) and e.name in self.consts and not any(e.name in s for s in self.scopes):
            return code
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
        return repr(f"{getattr(sp, 'file', None) or self.filename}:{sp.line}:{sp.col}")

    def push_scope(self):
        self.scopes.append(_Scope())

    def pop_scope(self):
        self.scopes.pop()

    def _global(self, preferred):
        candidate = preferred
        suffix = 0
        while candidate in self._globals:
            suffix += 1
            candidate = f"{preferred}_{suffix}"
        self._globals.add(candidate)
        return candidate

    def declare(self, name, *, shadow=False):
        cur = self.scopes[-1]
        if name in cur and not shadow:
            return cur[name]
        # Probe the live scopes directly. Copying the entire set of global
        # symbols per local makes lowering many small functions quadratic.
        base_name = py = sanitize(name)
        n = 1
        while (py in self._globals or any(py in group for group in self.drop_scopes)
               or any(py in s.allocated for s in self.scopes)):
            py = f"{base_name}_{n}"
            n += 1
        cur[name] = py
        cur.allocated.add(py)
        return py

    def lookup(self, name, *, storage=False, display=False):
        for idx in range(len(self.scopes) - 1, -1, -1):
            s = self.scopes[idx]
            if name in s:
                pyn = s[name]
                if self._closure_bases and idx < self._closure_bases[-1]:
                    self._closure_caps[-1].add(pyn)
                if not storage and pyn in s.cells:
                    pyn += "[0]"
                if display and s[name] in s.refs:
                    pyn += "[0]"
                return pyn
        raise CompileError(
            f"internal codegen error: name `{name}` was not declared (please report, slowly)")

    # ---------------------------------------------------------- entrypoint
    def gen(self, *, tests=None, release=False):
        self.release = release
        for item in self.program.items:
            if isinstance(item, A.FnDecl):
                self.fn_py[item.name] = self._global(sanitize(item.name))
                if item.name == "main":
                    self.has_main = True
                    main_result = item.ret
        for item in self.program.items:
            if isinstance(item, A.ExternCrate):
                pass
            elif isinstance(item, A.StructDecl):
                self.gen_struct(item)
            elif isinstance(item, A.EnumDecl):
                self.gen_enum(item)
        self._populate_glob_variants()
        # Associated functions can call methods declared in a later impl.
        for item in self.program.items:
            if isinstance(item, A.ImplBlock) and item.trait_name == "From" and item.methods:
                src, dst = base(item.methods[0].params[0].ty), base(item.methods[0].ret)
                self.from_conv_py[src, dst] = self._global(f"_rp_from_{sanitize(src)}_{sanitize(dst)}")
            if not isinstance(item, A.ImplBlock) or item.trait_name:
                continue
            cls = self.struct_py.get(item.target) or self.enum_py.get(item.target)
            fields = {self.field_name(f) for f, _ in self.program_fields(item.target)}
            for method in item.methods:
                key = (item.target, method.name)
                name = sanitize(method.name)
                if method.params and method.params[0].name == "self":
                    self.method_attr[key] = "_rp_method_" + name if name in fields else name
                else:
                    self.assoc_py[key] = self._global(f"{cls}_{name}")
        for item in self.program.items:
            if isinstance(item, A.ImplBlock):
                if item.trait_name is not None:
                    self.gen_trait_impl(item)
                else:
                    self.gen_impl(item)
        self.scopes = [_Scope()]
        for item in self.program.items:
            if isinstance(item, A.StaticDecl):
                self.static_py[item.name] = self.declare(item.name)
        for item in self.program.items:
            if isinstance(item, A.StaticDecl):
                init = (self._const_literal(item.ty, item.evaluated) if hasattr(item, "evaluated")
                        else self.gen_typed_value(item.expr, item.ty))
                self.emit(f"{self.static_py[item.name]} = {init}")
        for item in self.program.items:
            if isinstance(item, A.FnDecl):
                self.gen_fn(item)
        self.drops.emit(self)
        if tests is not None:
            from .runtime_source import test_driver_source
            self.lines.append(test_driver_source().strip("\n"))
            self.emit("")
            self.emit('if __name__ == "__main__":')
            self.emit("    _rp_init_stdio()")
            self.emit("    raise SystemExit(_rp_run_tests([")
            for test in tests:
                name = self.fn_py[test.symbol]
                self.emit(f"        ({test.name!r}, {name}, {test.ignore!r}, {test.should_panic!r}),")
            self.emit("    ]))")
        elif self.has_main:
            self.lines.append("")
            self.lines.append('if __name__ == "__main__":')
            self.lines.append("    _rp_init_stdio()")
            call = self.fn_py["main"] + "()"
            self.lines.append(f"    _rp_terminate({call})" if main_result != "()" else f"    {call}")
        body = self._integer_helpers() + "\n".join(self.lines) + "\n"
        return link_runtime(body, release=release)

    def _integer_helpers(self):
        """Specialize signed wrapping once per width used by this artifact."""
        lines = []
        for bits in sorted(self.signed_widths):
            sign = 1 << (bits - 1)
            mask = (1 << bits) - 1
            lines.extend((
                f"def _rp_narrow_i{bits}(value):",
                f"    if {-sign} <= value < {sign}:",
                "        return value",
                f"    return ((value + {sign:#x}) & {mask:#x}) - {sign:#x}",
                "",
                "",
            ))
        return "\n".join(lines)

    def _wrap_expression(self, ty, expr):
        bits, signed = _INT_SPEC[ty]
        if signed:
            self.signed_widths.add(bits)
            return f"_rp_narrow_i{bits}({expr})"
        return f"(({expr}) & {(1 << bits) - 1:#x})"

    def _integer_binary(self, op, left, right, ty, loc):
        # Division and remainder can panic even in a release build.
        if self.release and op in ("+", "-", "*"):
            return self._wrap_expression(ty, f"({left}) {op} ({right})")
        return _int_op_expr(op, left, right, ty, loc)

    # ------------------------------------------------------------- classes
    def _derive_keys(self, item, rank):
        derives = item.derives or ()
        if "PartialOrd" in derives:
            self.emit(f"_rp_rank = {rank}")
        if "Hash" in derives or "Ord" in derives:
            # BTreeMap uses a dictionary for storage and Rust order for views.
            self.emit("__hash__ = _rp_record_hash")

    def _debug_fields(self, item, types):
        # Runtime values lose the f32/f64 distinction and integer widths.
        # Encode generic slots by position so each instantiation can reuse
        # the same class, even for nested fields such as Option<Vec<T>>.
        params = {p.name: i for i, p in enumerate(item.tparams or ())}

        def encode(ty):
            if isinstance(ty, tuple):
                return tuple(encode(t) for t in ty)
            return params.get(ty, ty)

        layout = tuple(encode(self._debug_type(ty)) for ty in types)
        if layout:
            self.emit(f"_rp_debug_types = {layout!r}")

    def gen_struct(self, item):
        cls = self.struct_py[item.name] = self._global(sanitize(item.name))
        fields = [(f, self.field_name(f)) for f, _ in item.fields]
        self.emit(f"class {cls}:")
        self.ind += 1
        if "Copy" in (getattr(item, "derives", []) or []):
            self.emit("_rp_copy = True")
        labels = None if item.tuple else tuple(f for f, _ in fields)
        display = getattr(item, "_rp_orig_name", item.name)
        self.emit(f"_rp_shape = ({display!r}, {labels!r})")
        self._debug_fields(item, (ty for _, ty in item.fields))
        self._derive_keys(item, 0)
        if getattr(item, "reverse_order", False):
            self.emit("_rp_reverse_order = True")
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
            self.emit("return " + repr(display + "(") + " + "
                      + " + ".join(pieces) + " + " + repr(")"))
        elif fields:
            pieces = []
            for i, (rf, pyf) in enumerate(fields):
                pieces.append(repr(rf + ": "))
                pieces.append(f"_rp_debug(self.{pyf})")
                if i < len(fields) - 1:
                    pieces.append(repr(", "))
            self.emit("return " + repr(display + " { ") + " + "
                      + " + ".join(pieces) + " + " + repr(" }"))
        else:
            self.emit(f"return {display!r}")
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
        cls = self.enum_py[item.name] = self._global(sanitize(item.name))
        self.emit(f"class {cls}:")
        self.ind += 1
        if "Copy" in (getattr(item, "derives", []) or []):
            self.emit("_rp_copy = True")
        # All variants share a layout so assigning through an aggregate
        # reference can change the discriminant without losing aliases.
        width = max((len(fields or ()) for _, fields in item.variants), default=0)
        self.emit(f"__slots__ = {tuple(f'f{i}' for i in range(width))!r}")
        self.emit("def __repr__(self):")
        self.ind += 1
        self.emit("return self.__class__.__name__")
        self.ind -= 1
        self.ind -= 1
        for rank, (vname, fts) in enumerate(item.variants):
            vcls = self._global(f"{cls}_{sanitize(vname)}")
            self.variant_cls[(item.name, vname)] = vcls
            n = len(fts) if fts else 0
            self.emit("")
            self.emit(f"class {vcls}({cls}):")
            self.ind += 1
            self.emit("__slots__ = ()")
            self.emit(f"_rp_variant_fields = {tuple(f'f{i}' for i in range(n))!r}")
            self.emit(f"_rp_shape = ({vname!r}, {item.variant_fields.get(vname)!r})")
            self._debug_fields(item, fts or ())
            self._derive_keys(item, rank)
            if not fts:
                number = rank - 1 if item.name == getattr(self.program, "ordering_type", None) else rank
                self.emit(f"_rp_discriminant = {number}")
            if n:
                params = ", ".join(f"f{i}" for i in range(n))
                self.emit(f"def __init__(self, {params}):")
                self.ind += 1
                for i in range(n):
                    self.emit(f"self.f{i} = f{i}")
                self.ind -= 1
                self.emit("def __repr__(self):")
                self.ind += 1
                fields = item.variant_fields.get(vname)
                if fields is None:
                    pieces = [f"_rp_debug(self.f{i})" for i in range(n)]
                    left, right = vname + "(", ")"
                else:
                    pieces = [repr(label + ": ") + f" + _rp_debug(self.f{i})"
                              for i, label in enumerate(fields)]
                    left, right = vname + " { ", " }"
                body = ' + ", " + '.join(pieces)
                self.emit(f"return {left!r} + {body} + {right!r}")
                self.ind -= 1
            else:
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
        for m in item.methods:
            key = (item.target, m.name)
            if m.params and m.params[0].name == "self":
                pyfn = self._global(f"{cls}_{sanitize(m.name)}")
                self.gen_fn(m, name_override=pyfn)
                self.emit(f"{cls}.{self.method_attr[key]} = {pyfn}")
            else:
                self.gen_fn(m, name_override=self.assoc_py[key])
            self.emit("")

    def gen_trait_impl(self, item):
        cls = self.struct_py.get(item.target) or self.enum_py.get(item.target) or sanitize(item.target)
        trait = item.trait_name
        if trait == "From" and item.methods:
            m = item.methods[0]
            src = base(m.params[0].ty)
            dst = base(m.ret)
            pyfn = self.from_conv_py[src, dst]
            self.gen_fn(m, name_override=pyfn)
            self.emit("")
            return
        for m in item.methods:
            pyfn = self._global(f"{cls}_{sanitize(trait)}_{sanitize(m.name)}")
            self.gen_fn(m, name_override=pyfn)
            attr = trait_attr(trait, m.name)
            self.emit(f"{cls}.{attr} = {pyfn}")
            if trait in ("Display", "Debug") and m.name == "fmt":
                hook = f"_rp_format_{trait.lower()}"
                self.emit(f"{cls}.{hook} = _rp_custom_format({pyfn})")
                dunder = "__str__" if trait == "Display" else "__repr__"
                self.emit(f"{cls}.{dunder} = {cls}.{hook}")
            if trait == "Clone" and m.name == "clone":
                # Also dispatch handwritten implementations in nested derives.
                self.emit(f"{cls}.__deepcopy__ = lambda self, memo: self.{attr}()")
            if trait == "Drop" and m.name == "drop":
                self.emit(f"{cls}._rp_drop_impl = {pyfn}")
            self.emit("")
            if trait == "IntoIterator" and m.name == "into_iter":
                self.emit(f"{cls}.__iter__ = lambda self: iter(self.{attr}())")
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
                pyfn = self._global(f"{cls}_{sanitize(trait)}_{sanitize(m.name)}")
                self.gen_fn(m, name_override=pyfn)
                self.emit(f"{cls}.{trait_attr(trait, m.name)} = {pyfn}")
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
        parameters = []
        for p in fn.params:
            pyn = self.declare(p.name, shadow=p.name == "_")
            parameters.append((p, pyn))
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
        for p, name in parameters:
            if _boxed_ref(p.ty):
                self.scopes[-1].refs.add(name)
            if self._uses_cell(p, p.ty):
                self.scopes[-1].cells.add(name)
                self.emit(f"{name} = [{name}]")
        self_ty = getattr(fn.body, "self_type", None)
        subst = {"Self": self_ty} if self_ty else {}
        params = [(name + "[0]" if name in self.scopes[-1].cells else name, subst_type(p.ty, subst))
                  for p, name in parameters]
        self.gen_block(fn.body, "return", owners=params)
        self.ret_stack.pop()
        self.ind -= 1
        self.pop_scope()
        self.emit("")

    def _register_local(self, storage, ty):
        if self.needs_drop(ty):
            self.drop_scopes[-1][storage] = ty

    def _finish_scope(self, start, owners, locals_=None):
        """Protect just the blocks which own destructible values.

        A moved or not-yet-initialized slot is None. Python finally takes care
        of every exit, including ?, unwinding a panic and leaving a loop.
        Parameters and pattern bindings already exist when the body starts.
        """
        if locals_ is None:
            locals_ = self.drop_scopes[-1]
        owned = [(name, ty) for name, ty in owners if self.needs_drop(ty)]
        if not locals_ and not owned:
            if len(self.lines) == start:
                self.emit("pass")
            return
        body = self.lines[start:]
        del self.lines[start:]
        for place in locals_:
            if place.endswith("[0]"):
                self.emit(f"{place[:-3]} = [None]")
            else:
                self.emit(f"{place} = None")
        self.emit("try:")
        self.lines.extend("    " + line if line else "" for line in body)
        if not body:
            self.emit("    pass")
        self.emit("finally:")
        self.ind += 1
        for place, ty in reversed(owned + list(locals_.items())):
            self.emit(self.drops.call(ty, place))
        self.ind -= 1

    @contextmanager
    def _temporaries(self):
        """Borrowed temporary receivers live through the entire statement."""
        start = len(self.lines)
        self.temporary_scopes.append({})
        try:
            yield
        finally:
            slots = self.temporary_scopes.pop()
            if slots:
                self._finish_scope(start, (), slots)

    def _borrow_temporary(self, node):
        value = self.gen_expr(node)
        # A field, index or dereference projects an existing owner. Only
        # register the base expression, never a second copy of its member.
        if (self.temporary_scopes and not isinstance(node, (A.Ident, A.Field, A.Index, A.Unary))
                and self.needs_drop(getattr(node, "ty", ""))):
            value = self.save_value(value, "temporary")
            self.temporary_scopes[-1][value] = node.ty
        return value

    def _condition(self, expr):
        # A plain boolean condition drops its temporary receivers before
        # entering either branch. An if-let scrutinee lives into its arm.
        with self._temporaries():
            cond = self.gen_expr(expr)
            return self.save_value(cond, "cond") if self.temporary_scopes[-1] else cond

    def gen_block(self, block, tail_mode="void", *, target=None, owners=()):
        self.push_scope()
        self.drop_scopes.append({})
        start = len(self.lines)
        try:
            for stmt in block.stmts:
                with self._temporaries():
                    self.gen_stmt(stmt)
            expr = block.tail
            if expr is not None:
                with self._temporaries():
                    if isinstance(expr, (A.Break, A.Continue, A.Return)):
                        self.gen_stmt(expr)
                    elif target is not None:
                        self.emit(f"{target} = {self.gen_typed_value(expr)}")
                    elif tail_mode == "return" and self.ret_stack[-1] != "()":
                        self.emit(f"return {self.gen_typed_value(expr)}")
                    else:
                        self.gen_expr_stmt(expr)
            self._finish_scope(start, owners)
        finally:
            self.drop_scopes.pop()
            self.pop_scope()

    def gen_block_into(self, block, target):
        self.gen_block(block, target=target)

    # ---------------------------------------------------------- statements
    def gen_stmt(self, s):
        if isinstance(s, A.Let):
            self.gen_let(s)
        elif isinstance(s, A.ExprStmt):
            self.gen_expr_stmt(s.expr)
        elif isinstance(s, A.Return):
            self.emit("return" if s.expr is None else f"return {self.gen_typed_value(s.expr)}")
        elif isinstance(s, A.While):
            self.gen_while(s)
        elif isinstance(s, A.WhileLet):
            self.gen_while_let(s)
        elif isinstance(s, A.Loop):
            self.gen_loop(s)
        elif isinstance(s, A.For):
            self.gen_for(s)
        elif isinstance(s, (A.Break, A.Continue)):
            target = self.loop_targets[-1]
            if isinstance(s, A.Break) and s.value is not None:
                value = self.gen_typed_value(s.value)
                self.emit(f"{target} = {value}" if target else value)
            self.emit("break" if isinstance(s, A.Break) else "continue")
        elif isinstance(s, A.UnsafeStmt):
            self.gen_block(s.body, "void")
        else:
            raise CompileError(f"internal codegen error: unhandled statement {type(s).__name__}")

    def gen_let(self, s):
        if getattr(s, "place_only", False):
            return
        if s.value is None:
            if s.name != "_":
                pyn = self.declare(s.name, shadow=True)
                ty = getattr(s, "inferred_ty", s.ty) or ""
                cell = self._uses_cell(s, ty)
                if cell:
                    self.scopes[-1].cells.add(pyn)
                    self.emit(f"{pyn} = [None]")
                if _boxed_ref(ty):
                    self.scopes[-1].refs.add(pyn)
                self._register_local(self.lookup(s.name), ty)
            return
        if s.pat is not None:
            with self._pattern_source(s.value, binding=True) as (tmp, ref):
                test, binds = self.gen_pattern(s.pat, tmp, ref)
                if s.else_block is not None:
                    self.emit(f"if not ({test}):")
                    self.ind += 1
                    self.gen_block(s.else_block)
                    self.ind -= 1
                self._bind_pattern(binds)
                for storage, ty in self._commit_pattern(binds):
                    self._register_local(storage, ty)
            return
        val = self.gen_typed_value(s.value, s.ty)
        if s.name == "_":
            self._discard_value(s.value, val)
            return
        pyn = self.declare(s.name, shadow=True)
        vty = getattr(s, "inferred_ty", None) or s.ty or getattr(s.value, "ty", "")
        if _boxed_ref(vty):
            self.scopes[-1].refs.add(pyn)
        if self._uses_cell(s, vty):
            self.scopes[-1].cells.add(pyn)
            self.emit(f"{pyn} = [{val}]")
            pyn = self.lookup(s.name)
        else:
            self.emit(f"{pyn} = {val}")
        self._register_local(pyn, vty)

    def gen_loop(self, s, target=None):
        self.emit("while True:")
        self.ind += 1
        self.loop_targets.append(target)
        self.gen_block(s.body, "void")
        self.loop_targets.pop()
        self.ind -= 1

    def gen_while(self, s):
        self.emit("while True:")
        self.ind += 1
        cond = self._condition(s.cond)
        self.emit(f"if not ({cond}):")
        self.ind += 1
        self.emit("break")
        self.ind -= 1
        self.loop_targets.append(None)
        self.gen_block(s.body, "void")
        self.loop_targets.pop()
        self.ind -= 1

    def gen_while_let(self, s):
        self.push_scope()
        self.emit("while True:")
        self.ind += 1
        with self._temporaries(), self._pattern_source(s.value) as (tmp, ref):
            cond, binds = self.gen_pattern(s.pattern, tmp, ref)
            self.emit(f"if not ({cond}):")
            self.emit("    break")
            self._bind_pattern(binds)
            self.loop_targets.append(None)
            self.gen_block(s.body, owners=self._commit_pattern(binds))
            self.loop_targets.pop()
        self.ind -= 1
        self.pop_scope()

    def save_value(self, code, stem="value"):
        tmp = self.fresh(stem)
        self.emit(f"{tmp} = {code}")
        return tmp

    def _ordered(self, nodes, *, transfer=False, first=None):
        """Evaluate operands left to right, including statement-valued ones.

        Python evaluates inline arguments in order, but a later Rust block or
        `?` can require statements before the call. Materialize earlier values
        just before such a prelude. Simple expressions stay inline.
        """
        lower = self.gen_typed_value if transfer else self.gen_expr
        values = []
        saved = 0
        for i, node in enumerate(nodes):
            start = len(self.lines)
            emit = first if i == 0 and first is not None else lower
            value = emit(node) if node is not None else "None"
            if len(self.lines) > start and saved < i:
                prelude = self.lines[start:]
                del self.lines[start:]
                for j in range(saved, i):
                    prior = nodes[j]
                    if prior is None or isinstance(prior, (A.IntLit, A.FloatLit, A.BoolLit, A.StrLit)):
                        continue
                    ty = getattr(prior, "ty", "")
                    moves = transfer and (j != 0 or first is None)
                    if moves and self.needs_drop(ty) and self.drop_scopes:
                        # A later operand may return early before the call
                        # takes ownership. Until then this slot owns the value.
                        slot = self.save_value(f"[{values[j]}]", "arg")
                        self._register_local(f"{slot}[0]", ty)
                        values[j] = f"_rp_mem_replace({slot}, None)"
                    else:
                        values[j] = self.save_value(values[j], "arg")
                self.lines.extend(prelude)
                saved = i
            values.append(value)
        return values

    def gen_assignment(self, e):
        # Rust evaluates the RHS first for plain assignment and primitive
        # compound operators. The place (including its index) is evaluated once.
        place = e.place
        ty = base(getattr(place, "ty", ""))
        rhs = self.gen_typed_value(e.value)
        if not isinstance(place, A.Ident) or self.needs_drop(ty):
            rhs = self.save_value(rhs, "rhs")
        if isinstance(place, A.Ident):
            target = self.lookup(place.name)
        elif isinstance(place, A.Unary) and place.op == "*":
            if not _boxed_ref(getattr(place.expr, "ty", "")):
                dest = self.gen_expr(place.expr)
                if self.needs_drop(ty):
                    dest = self.save_value(dest, "dest")
                    self.emit(self.drops.call(ty, dest))
                self.emit(f"_rp_assign_referent({dest}, {rhs})")
                return
            ref = self._raw_expr(place.expr)
            if not isinstance(place.expr, A.Ident):
                ref = self.save_value(ref, "ref")
            target = f"{ref}[0]"
        else:
            ref = self.save_value(self._place_ref(place), "ref")
            target = f"{ref}[0]"
        if e.op is not None:
            if ty in _INT_SPEC:
                rhs = self._integer_binary(e.op, target, rhs, ty, self.loc(e))
            elif ty in _FLOAT_PRIMS and e.op in ("/", "%"):
                helper = "_rp_fdiv" if e.op == "/" else "_rp_fmod"
                rhs = f"{helper}({target}, {rhs})"
            else:
                rhs = f"({target} {e.op} {rhs})"
            if ty == "f32":
                rhs = f"_rp_f32({rhs})"
        elif self.needs_drop(getattr(place, "ty", "")):
            self.emit(self.drops.call(place.ty, target))
        self.emit(f"{target} = {rhs}")

    def gen_expr_stmt(self, e):
        if isinstance(e, A.Assign):
            self.gen_assignment(e)
        elif isinstance(e, (A.IfExpr, A.IfLetExpr)):
            self.gen_if_into(e, None)
        elif isinstance(e, A.MatchExpr):
            self.gen_match(e, None)
        elif isinstance(e, A.BlockExpr):
            self.gen_block(e.block, "void")
        elif isinstance(e, (A.Loop, A.Return, A.Break, A.Continue)):
            self.gen_stmt(e)
        else:
            text = self.gen_expr(e)
            if text:
                self._discard_value(e, text)

    def _discard_value(self, expr, text):
        ty = getattr(expr, "ty", "")
        is_place = isinstance(expr, (A.Ident, A.Field, A.Index))
        if self.needs_drop(ty) and (not is_place or getattr(expr, "moved_out", False)):
            text = self.drops.call(ty, text)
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

    def gen_for(self, s):
        self.push_scope()
        it = s.iter
        if isinstance(it, A.Range):
            a, b = self._ordered([it.start, it.end])
            if it.inclusive:
                rng = f"range({a}, ({b}) + 1)"
            else:
                rng = f"range({a}, {b})"
        else:
            rng = self.gen_expr(it)
            raw_it = it.expr if isinstance(it, A.Unary) and it.op in ("&", "&mut") else it
            it_ty = getattr(it, "ty", None) or getattr(raw_it, "ty", "")
            it_head = type_head(base(it_ty))[0]
            if it_head in ("BTreeMap", "HashMap"):
                value = type_head(base(it_ty))[1][1]
                boxed = is_mut_ref(it_ty) and _boxed_ref("&mut " + value)
                rng = f"_rp_map_iter({rng}, sorted_keys={it_head == 'BTreeMap'}, boxed={boxed})"
            elif it_head == "HashSet":
                rng = f"_rp_iter({rng})"
            elif it_head in ("Option", "Result"):
                if is_mut_ref(it_ty) and _boxed_ref(s.elem_ty):
                    rng = f"_rp_value_view({rng}, True, False)"
                params = type_head(base(it_ty))[1]
                err = params[1] if it_head == "Result" and not is_ref(it_ty) else None
                rng = (f"_rp_into_iter({rng}, {self.drops.callback(s.elem_ty)}, "
                       f"{self.drops.callback(err)})")
            elif (is_mut_ref(it_ty) and _boxed_ref(s.elem_ty)
                  and not self.drops.iterator(base(it_ty)) and it_head not in self.drops.custom_iters):
                rng = f"_rp_iter_mut({rng})"
        elem_ty = getattr(s, "elem_ty", "")
        source_ty = getattr(it, "ty", "")
        cleanup = self.needs_drop(source_ty) and not isinstance(it, A.Range)
        if cleanup:
            if array_parts(source_ty) is not None or it_head in ("Vec", "VecDeque", "HashSet",
                                                               "HashMap", "BTreeMap"):
                rng = f"_RpListIter({rng}, {self.drops.callback(elem_ty)})"
            elif it_head in self.drops.custom_iters:
                rng = f"_RpOwnedCursor({rng}, {self.drops.function(source_ty)})"
            rng = self.save_value(f"iter({rng})", "iter")
            self.emit("try:")
            self.ind += 1
        target = self.fresh("item") if s.pat is not None else self.declare(s.var)
        self.emit(f"for {target} in {rng}:")
        self.ind += 1
        if s.pat is None:
            if self.needs_cp(elem_ty):
                self.emit(f"{target} = _rp_cp({target})")
            if _boxed_ref(elem_ty):
                self.scopes[-1].refs.add(target)
            owners = [(target, elem_ty)]
        else:
            owners = self._bind_owned_pattern(s.pat, target, elem_ty)
        self.loop_targets.append(None)
        self.gen_block(s.body, owners=owners)
        self.loop_targets.pop()
        self.ind -= 1
        if cleanup:
            self.ind -= 1
            self.emit("finally:")
            self.emit(f"    _rp_drop_iter({rng})")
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
            with self._pattern_source(e.value) as (tmp, ref):
                cond, binds = self.gen_pattern(e.pattern, tmp, ref)
                self.emit(f"if {cond}:")
                self.ind += 1
                self.push_scope()
                self._bind_pattern(binds)
                self.gen_block(e.then, target=target, owners=self._commit_pattern(binds))
                self.pop_scope()
                self.ind -= 1
                self._gen_else_into(e.els, target)
        else:
            cond = self._condition(e.cond)
            self.emit(f"if {cond}:")
            self.ind += 1
            self.gen_block(e.then, target=target)
            self.ind -= 1
            self._gen_else_into(e.els, target)

    def _gen_else_into(self, els, target):
        if els is None:
            return
        self.emit("else:")
        self.ind += 1
        if (isinstance(els, A.Block) and not els.stmts
                and isinstance(els.tail, (A.IfExpr, A.IfLetExpr))):
            self.gen_if_into(els.tail, target)
        else:
            self.gen_block(els, target=target)
        self.ind -= 1

    # --------------------------------------------------------------- match
    def gen_match(self, e, target=None):
        with self._pattern_source(e.scrut) as (tmp, ref):
            matched = self.fresh("matched")
            self.emit(f"{matched} = False")
            for arm in e.arms:
                patterns = arm.pattern.alts if isinstance(arm.pattern, A.PatOr) else [arm.pattern]
                for pattern in patterns:
                    cond, binds = self.gen_pattern(pattern, tmp, ref)
                    self.emit(f"if not {matched} and ({cond}):")
                    self.ind += 1
                    self.push_scope()
                    try:
                        self._bind_pattern(binds)
                        if arm.guard is not None:
                            guard = self._condition(arm.guard)
                            self.emit(f"if {guard}:")
                            self.ind += 1
                        self.emit(f"{matched} = True")
                        owners = self._commit_pattern(binds)
                        self.gen_block(arm.body, target=target, owners=owners)
                        if arm.guard is not None:
                            self.ind -= 1
                    finally:
                        self.pop_scope()
                        self.ind -= 1

    def _uses_cell(self, node, ty):
        return (getattr(node, "address_taken", False)
                or (getattr(node, "pattern_source", False) and self.needs_drop(ty)))

    @contextmanager
    def _pattern_source(self, expr, *, binding=False):
        """Evaluate once. Temporary scrutinees own all unmatched fields."""
        ty = getattr(expr, "ty", "")
        # Dereferencing a loan never makes its referent a new temporary,
        # even when the loan came from a method call. Aggregate references
        # are the objects themselves, so field projections must use the
        # original object rather than a one-element box or a copy.
        deref = (isinstance(expr, A.Unary) and expr.op == "*"
                 and is_ref(getattr(expr.expr, "ty", "")))
        owned = not deref and self.needs_drop(ty)
        ref = ""
        temporary = owned and place_of(expr) is None
        if getattr(expr, "pattern_reference_slot", False):
            ref = self.save_value(self._place_ref(expr), "ref")
        elif _boxed_ref(ty):
            ref = self.save_value(self._raw_expr(expr), "ref")
        elif deref:
            if _boxed_ref(expr.expr.ty):
                ref = self.save_value(self._raw_expr(expr.expr), "ref")
        elif temporary:
            ref = self.save_value(f"[{self.gen_expr(expr)}]", "scrutinee")
            if binding and getattr(expr, "pattern_borrow", False):
                self._register_local(f"{ref}[0]", ty)
                temporary = False
        elif owned or getattr(expr, "pattern_address", False):
            ref = self.save_value(self._place_ref(expr), "ref")
        tmp = self.save_value(f"{ref}[0]" if ref else self.gen_expr(expr), "match")
        if temporary:
            self.emit("try:")
            self.ind += 1
        yield tmp, ref
        if temporary:
            self.ind -= 1
            self.emit("finally:")
            self.emit("    " + self.drops.call(ty, f"{ref}[0]"))

    def _bind_pattern(self, binds):
        for b in binds:
            name = self.declare(b.node.name, shadow=True)
            value = self._bind_rhs(b.value, b.ty)
            if _boxed_ref(b.ty):
                self.scopes[-1].refs.add(name)
                value = b.source or value
            if self._uses_cell(b.node, b.ty):
                self.scopes[-1].cells.add(name)
                value = f"[{value}]"
            self.emit(f"{name} = {value}")
            b.storage = self.lookup(b.node.name)

    def _bind_owned_pattern(self, pattern, value, ty):
        """A loop item or closure argument still owns its wildcard fields."""
        slot = self.save_value(f"[{value}]", "item") if self.needs_drop(ty) else ""
        _, binds = self._child_pattern(pattern, value, slot)
        self._bind_pattern(binds)
        owners = self._commit_pattern(binds)
        if slot:
            owners.insert(0, (f"{slot}[0]", ty))
        return owners

    def _commit_pattern(self, binds):
        """Transfer ownership only after the guard succeeds."""
        owners = []
        for b in binds:
            if self.needs_drop(b.ty):
                if b.source:
                    self.emit(f"{b.source}[0] = None")
                owners.append((b.storage, b.ty))
        return owners

    def _bind_rhs(self, acc, bty):
        if is_ref(bty or ""):
            return acc
        return f"_rp_cp({acc})" if self.needs_cp(bty) else acc

    def _child_pattern(self, pat, value, source):
        # Matching Some(&mut T) binds the pointer stored in the payload.
        # Matching &mut Some(T) binds the address of the payload slot.
        if _boxed_ref(getattr(pat, "matched_ty", "")) and not getattr(pat, "borrow_mode", ""):
            return self.gen_pattern(pat, f"{value}[0]", value)
        return self.gen_pattern(pat, value, source)

    def gen_pattern(self, pat, tmp, ref=""):
        """Return a condition and bindings with their original storage."""
        if isinstance(pat, A.PatRef):
            return self.gen_pattern(pat.sub, tmp, ref)
        if isinstance(pat, A.PatWild):
            return "True", []
        if isinstance(pat, A.PatIdent):
            if getattr(pat, "unit_constructor", False):
                return f"isinstance({tmp}, {self.struct_py[pat.name]})", []
            subpat = getattr(pat, "subpat", None)
            if subpat is not None:
                cond, binds = self.gen_pattern(subpat, tmp, ref)
                return cond, [_Binding(pat, tmp, ref)] + binds
            return "True", [_Binding(pat, tmp, ref)]
        if isinstance(pat, A.PatAt):
            cond, binds = self.gen_pattern(pat.sub, tmp, ref)
            return cond, [_Binding(pat, tmp, ref)] + binds
        if isinstance(pat, A.PatSlice):
            layout = self.hir.slice_patterns[id(pat)] if self.hir else pat.layout
            op = ">=" if layout.has_rest else "=="
            conds, binds = [f"len({tmp}) {op} {layout.minimum}"], []
            for sub, index in zip(pat.items, layout.projections()):
                if isinstance(sub, A.PatWild):
                    continue
                if index is None:
                    start, end = layout.prefix, f"len({tmp}) - {layout.suffix}"
                    value = f"_RpSlice({tmp}, {start}, {end})"
                    if not getattr(sub, "borrow_mode", ""):
                        value = f"list({value})"
                    source = f"_RpRangeRef({tmp}, {start}, {end})"
                else:
                    value = f"{tmp}[{index}]"
                    source = f"_RpMapRef({tmp}, {index})"
                test, children = self._child_pattern(sub, value, source)
                if test != "True":
                    conds.append(test)
                binds.extend(children)
            return " and ".join(conds), binds
        if isinstance(pat, A.PatTuple):
            conds, binds = [], []
            for i, sub in enumerate(pat.items):
                child_ref = f"_RpTupleRef({ref}, {i})" if ref else ""
                c, b = self._child_pattern(sub, f"{tmp}[{i}]", child_ref)
                conds.append(c)
                binds.extend(b)
            return (" and ".join(conds) if conds else "True"), binds
        if isinstance(pat, A.PatOr):
            choices = [self.gen_pattern(alt, tmp, ref) for alt in pat.alts]
            cond = "(" + " or ".join(f"({c})" for c, _ in choices) + ")"
            binds = choices[-1][1]
            for binding in binds:
                for test, alternatives in reversed(choices[:-1]):
                    alt = next(b for b in alternatives if b.node.name == binding.node.name)
                    if alt.value != binding.value:
                        binding.value = f"({alt.value} if {test} else {binding.value})"
                    if alt.source and binding.source and alt.source != binding.source:
                        binding.source = f"({alt.source} if {test} else {binding.source})"
            return cond, binds
        if isinstance(pat, A.PatRange):
            left = f"{self._lit(pat.start)} <= " if pat.start else ""
            op = "<=" if pat.inclusive else "<"
            right = f" {op} {self._lit(pat.end)}" if pat.end else ""
            return f"({left}{tmp}{right})", []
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
                cls = (self.struct_py[parts[0]] if len(parts) == 1
                       else self.variant_cls[(parts[0], parts[1])])
                slots = ([self.field_name(x) for x in pat.field_slots]
                         if pat.field_names is not None else [f"f{i}" for i in range(len(subs))])
            conds = [f"isinstance({tmp}, {cls})"]
            binds = []
            for sub, slot in zip(subs, slots):
                child_ref = f"_RpAttrRef({tmp}, {slot!r})"
                c, b = self._child_pattern(sub, f"{tmp}.{slot}", child_ref)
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
        """Read an expression, implicitly dereferencing scalar and String loans."""
        value = self._raw_expr(e)
        return f"{value}[0]" if _boxed_ref(getattr(e, "ty", "")) else value

    def _raw_expr(self, e):
        """Move an owned place once and invalidate its old drop slot."""
        if getattr(e, "moved_out", False) and self.needs_drop(getattr(e, "ty", "")):
            if isinstance(e, A.Ident):
                source = self.lookup(e.name)
                temp = self.save_value(source, "move")
                self.emit(f"{source} = None")
                return temp
            if isinstance(e, A.Field):
                return f"_rp_mem_replace({self._place_ref(e)}, None)"
        return self._stored_expr(e)

    def _const_literal(self, ty, value):
        if ty == "char":
            return f"_RpChar({value!r})"
        if isinstance(value, float) and not (-float("inf") < value < float("inf")):
            return f"float({str(value)!r})"
        if isinstance(value, ConstSome):
            return f"_RpSome({self._const_literal(value.item.ty, value.item.data)})"
        if isinstance(value, ConstRecord):
            fields = [self._const_literal(v.ty, v.data) for _, v in value.fields]
            return self.struct_py[value.name] + "(" + ", ".join(fields) + ")"
        if isinstance(value, bytes):
            return f"list({value!r})"
        if isinstance(value, list):
            elem = slice_elem(base(ty)) or array_parts(base(ty))[0]
            if len(value) > 1 and all(v is value[0] for v in value):
                # Re-evaluate nested arrays/records for every element. List
                # multiplication would alias the same mutable Python object.
                return f"[{self._const_literal(elem, value[0])} for _ in range({len(value)})]"
            return "[" + ", ".join(self._const_literal(elem, v) for v in value) + "]"
        if isinstance(value, tuple):
            parts = [self._const_literal(t, v) for t, v in zip(tuple_elems(ty), value)]
            return "(" + ", ".join(parts) + ("," if len(parts) == 1 else "") + ")"
        return repr(value)

    def _stored_expr(self, e):
        """Produce the stored value, retaining reference identity at transfers."""
        if isinstance(e, A.Loop):
            result = self.fresh("loop")
            self.gen_loop(e, result)
            return result
        if isinstance(e, (A.Return, A.Break, A.Continue)):
            self.gen_stmt(e)
            return "None"
        if isinstance(e, A.IntLit):
            return str(e.value)
        if isinstance(e, A.FloatLit):
            if not (-float("inf") < e.value < float("inf")):
                return f"float({str(e.value)!r})"
            return f"_rp_f32({e.value!r})" if e.ty == "f32" else repr(e.value)
        if isinstance(e, A.ByteStrLit):
            return f"list({e.value!r})"
        if isinstance(e, A.StrLit):
            return repr(e.value)
        if isinstance(e, A.CharLit):
            return f"_RpChar({e.value!r})"
        if isinstance(e, A.BoolLit):
            return "True" if e.value else "False"
        if isinstance(e, A.Ident):
            if getattr(e, "unit_constructor", False):
                return f"{self.struct_py[e.name]}()"
            if e.name == "None":
                return "None"
            builtin_ctors = {"Some": "_RpSome", "Ok": "_RpOk", "Err": "_RpErr"}
            if e.name in builtin_ctors and getattr(e, "fn_item_kind", None) == "builtin_ctor":
                return builtin_ctors[e.name]
            if getattr(e, "fn_item_kind", None) == "tuple_struct" and e.name in self.struct_py:
                return self.struct_py[e.name]
            if e.resolved_item and e.name in self.static_py:
                return self.static_py[e.name]
            if e.name in self.glob_variant_cls and not e.resolved_item and not any(e.name in s for s in self.scopes):
                vcls = self.glob_variant_cls[e.name]
                if getattr(e, "fn_item_kind", None) == "variant":
                    return vcls
                return f"{vcls}()"
            if e.name in self.fn_py and (e.resolved_item or not any(e.name in s for s in self.scopes)):
                return self.fn_py[e.name]
            if e.name in self.consts and (e.resolved_item or not any(e.name in s for s in self.scopes)):
                return self._const_literal(e.ty, self.consts[e.name])
            return self.lookup(e.name)
        if isinstance(e, A.Path):
            if getattr(e, "os_str_callback", False):
                return "_RpSome"
            if getattr(e, "order_callback", False):
                return f"(lambda a, b: _rp_compare(a, b, {self._order_variants()}, False))"
            if hasattr(e, "constructor"):
                return f"(lambda: {self.gen_call(e.constructor)})"
            if hasattr(e, "constant"):
                return self._const_literal(e.ty, e.constant)
            parts = e.parts
            if parts == ["Option", "None"]:
                return "None"
            if len(parts) == 2 and (parts[0], parts[1]) in self.variant_cls:
                cls_name = self.variant_cls[(parts[0], parts[1])]
                if getattr(e, "fn_item_kind", None) == "variant":
                    return cls_name
                return f"{cls_name}()"
            raise CompileError(f"internal codegen error: unhandled path `{'::'.join(parts)}`")
        if isinstance(e, A.Cast):
            return self.gen_cast(e)
        if isinstance(e, A.Unary):
            if e.op == "&mut" and _boxed_ref(getattr(e, "ty", "")):
                if _boxed_ref(getattr(e.expr, "ty", "")) and not _is_mut_mut_ref(e.ty):
                    return self._raw_expr(e.expr)
                return self._place_ref(e.expr)
            inner = self.gen_expr(e.expr)
            if e.op == "-":
                ety = base(getattr(e.expr, "ty", ""))
                if ety in _INT_SPEC and not isinstance(e.expr, A.IntLit):
                    if self.release:
                        return self._wrap_expression(ety, f"-({inner})")
                    bits, sg = _int_code(ety)
                    return f"_rp_ineg_w({inner}, {bits}, {sg}, {self.loc(e)})"
                return f"(-{inner})"
            if e.op == "!":
                ety = base(getattr(e.expr, "ty", ""))
                if ety in _INT_SPEC:
                    if self.release:
                        return self._wrap_expression(ety, f"~({inner})")
                    bits, sg = _int_code(ety)
                    return f"_rp_inot_w({inner}, {bits}, {sg})"
                return f"(not {inner})"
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
            recv = self._borrow_temporary(e.recv)
            if e.name.isdigit():
                if self._is_struct_ty(getattr(e.recv, "ty", "")):
                    return f"{recv}.f{e.name}"
                return f"{recv}[{e.name}]"
            return f"{recv}.{sanitize(e.name)}"
        if isinstance(e, A.Index):
            if isinstance(e.index, A.Range):
                return self.gen_slice(e)
            recv, index = self._ordered([e.recv, e.index])
            if getattr(e, "map_index", False):
                return f"_rp_map_index({recv}, {index}, {self.loc(e)})"
            return f"_rp_index({recv}, {index}, {self.loc(e)})"
        if isinstance(e, A.Range):
            start, end = self._ordered([e.start, e.end])
            return f"_rp_range({start}, {end}, {'True' if e.inclusive else 'False'})"
        if isinstance(e, A.Macro):
            return self.gen_macro(e)
        if isinstance(e, A.WriteMacro):
            return self.gen_write_macro(e)
        if isinstance(e, A.StructLit):
            return self._record_literal(e)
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
            parts = self._ordered(e.items, transfer=True)
            if len(parts) == 1:
                return f"({parts[0]},)"
            return "(" + ", ".join(parts) + ")"
        if isinstance(e, A.ArrayLit):
            if e.repeat:
                first = e.items[0]
                tmp = self.save_value(self.gen_typed_value(first), "arr")
                count = e.repeat_count
                if count == 0:
                    if self.needs_drop(first.ty):
                        self.emit(self.drops.call(first.ty, tmp))
                    return "[]"
                if count == 1:
                    return f"[{tmp}]"
                return f"[_rp_cp({tmp}) for _ in range({count})]"
            return "[" + ", ".join(self._ordered(e.items, transfer=True)) + "]"
        if isinstance(e, A.Assign):
            self.gen_expr_stmt(e)
            return "None"
        if isinstance(e, A.Closure):
            return self.gen_closure(e)
        raise CompileError(f"internal codegen error: unhandled expression {type(e).__name__}",
                           span=getattr(e, "span", None))

    def _record_literal(self, e):
        variant = getattr(e, "variant", None)
        cls = self.variant_cls[variant] if variant else self.struct_py[e.name]
        nodes = [value for _, value in e.fields]
        if e.update is not None:
            nodes.append(e.update)
        values = self._ordered(nodes, transfer=True)
        base_var = None
        if e.update is not None:
            # Field expressions precede the base even if the base needs
            # statements. It runs once regardless of the number of fields.
            source = values.pop()
            values = [self.save_value(v, "field") for v in values]
            base_var = self.save_value(source, "base")
        parts = []
        for (field, _), value in zip(e.fields, values):
            key = e.variant_slots[field] if variant else self.field_name(field)
            parts.append(f"{key}={value}")
        if base_var:
            for field, ty in e.update_fields:
                key = self.field_name(field)
                value = f"{base_var}.{key}"
                if self.needs_drop(ty):
                    value = f"_rp_mem_replace(_RpAttrRef({base_var}, {key!r}), None)"
                elif self.needs_cp(ty):
                    value = f"_rp_cp({value})"
                parts.append(f"{key}={value}")
        result = f"{cls}({', '.join(parts)})"
        if base_var and self.needs_drop(e.update.ty) and place_of(e.update) is None:
            result = self.save_value(result, "updated")
            self.emit(self.drops.call(e.update.ty, base_var))
        return result

    def gen_closure(self, e):
        """Lower each owned capture to a persistent, per-instance cell.

        A default parameter bound to an immutable scalar would reset on every
        invocation. An environment slot survives successive FnMut calls.
        Borrowed captures continue to use the enclosing Python bindings.
        """
        name = self.fresh("closure")
        captured = []
        for rust_name, ty in getattr(e, "owned_captures", {}).items():
            source = self.lookup(rust_name)
            value = f"_rp_cp({source})" if self.needs_cp(ty) else source
            cell = self.save_value(f"[{value}]", "capture")
            if self.needs_drop(ty):
                self.emit(f"{source} = None")
                self._register_local(cell + "[0]", ty)
            captured.append((rust_name, ty, cell))

        self.push_scope()
        self._closure_bases.append(len(self.scopes) - 1)
        self._closure_caps.append(set())
        def_indent = self.ind
        header_idx = len(self.lines)
        self.emit(f"def {name}():")
        self.ind += 1
        try:
            defaults = []
            for rust_name, ty, cell in captured:
                py = self.declare(rust_name)
                self.scopes[-1].cells.add(py)
                if _boxed_ref(ty):
                    self.scopes[-1].refs.add(py)
                defaults.append(f"{py}={cell}")
            params = []
            owners = []
            for i, p in enumerate(e.params):
                ty = e.param_types[i]
                if p.pat is not None:
                    py = self.fresh(f"arg{i}")
                    owners.extend(self._bind_owned_pattern(p.pat, py, ty))
                else:
                    py = self.declare(p.name, shadow=True)
                    if self._uses_cell(p, ty):
                        self.scopes[-1].cells.add(py)
                        self.emit(f"{py} = [{py}]")
                    if _boxed_ref(ty):
                        self.scopes[-1].refs.add(py)
                    owners.append((self.lookup(p.name), ty))
                params.append(py)
            self.ret_stack.append(e.ret_ty)
            try:
                block = e.body.block if isinstance(e.body, A.BlockExpr) else A.Block([], e.body)
                self.gen_block(block, "return", owners=owners)
            finally:
                self.ret_stack.pop()
            self.lines[header_idx] = "    " * def_indent + f"def {name}({', '.join(params + defaults)}):"
            outer = self._closure_caps[-1]
            if outer:
                self.lines.insert(header_idx + 1, "    " * (def_indent + 1)
                                  + "nonlocal " + ", ".join(sorted(outer)))
        finally:
            self.ind -= 1
            self._closure_caps.pop()
            self._closure_bases.pop()
            self.pop_scope()
        return name

    def gen_slice(self, e):
        rng = e.index
        recv, start, end = self._ordered([e.recv, rng.start, rng.end])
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
            elif getattr(e, "enum_discriminant", False):
                val = f"({inner})._rp_discriminant"
            else:
                val = inner
            if self.release and src in _INT_SPEC:
                return self._wrap_expression(dst, val)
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
        if op in ("&&", "||"):
            left = self.gen_expr(e.left)
            # RHS lowering can emit statements (blocks, ?, calls with writeback).
            # They must be inside the branch, including when the RHS returns.
            tmp = self.fresh("bool")
            self.emit(f"{tmp} = {left}")
            self.emit(f"if {tmp}:" if op == "&&" else f"if not {tmp}:")
            self.ind += 1
            self.emit(f"{tmp} = {self.gen_expr(e.right)}")
            self.ind -= 1
            return tmp
        left, right = self._ordered([e.left, e.right])
        lt = base(getattr(e.left, "ty", ""))
        if lt in _INT_SPEC:
            if op in ("+", "-", "*", "/", "%", "<<", ">>"):
                return self._integer_binary(op, left, right, lt, self.loc(e))
        if (op in ("<", ">", "<=", ">=") and lt not in _INT_SPEC
                and lt not in _FLOAT_PRIMS and lt not in ("char", "str", "String", "bool")):
            return f"(_rp_order_key({left}) {op} _rp_order_key({right}))"
        expr = f"({left} {op} {right})"
        if lt in _FLOAT_PRIMS:
            if op == "/":
                expr = f"_rp_fdiv({left}, {right})"
            if op == "%":
                expr = f"_rp_fmod({left}, {right})"
            if lt == "f32" and op in ("+", "-", "*", "/", "%"):
                expr = f"_rp_f32({expr})"
        return expr

    def _place_ref(self, node):
        """Borrow a place once. Writes via the reference update that exact place."""
        if isinstance(node, A.Ident) and any(node.name in scope for scope in self.scopes):
            name = self.lookup(node.name, storage=True)
            if self.lookup(node.name) != name:
                return name
        if isinstance(node, A.Field):
            if node.name.isdigit() and is_tuple(base(getattr(node.recv, "ty", ""))):
                parent = (self._raw_expr(node.recv) if _boxed_ref(getattr(node.recv, "ty", ""))
                          else self._place_ref(node.recv))
                return f"_RpTupleRef({parent}, {int(node.name)})"
            recv = self.gen_expr(node.recv)
            field = "f" + node.name if node.name.isdigit() else sanitize(node.name)
            return f"_RpAttrRef({recv}, {field!r})"
        if isinstance(node, A.Index) and not isinstance(node.index, A.Range):
            recv, index = self._ordered([node.recv, node.index])
            return f"_rp_index_ref({recv}, {index}, {self.loc(node)})"
        if isinstance(node, A.Unary) and node.op == "*":
            # A reborrow such as mem::replace(&mut *p, new) has the
            # same storage and ownership semantics as passing p directly.
            return self._mem_ref(node.expr)
        return f"[{self.gen_expr(node)}]"

    def _mem_ref(self, expr):
        if isinstance(expr, A.Unary) and expr.op == "&mut":
            return self._place_ref(expr.expr)
        value = self._raw_expr(expr)
        if _boxed_ref(getattr(expr, "ty", "")):
            return value
        return f"_RpAggregateRef({value})"

    def gen_call(self, e):
        kind = getattr(e, "call_kind", None)
        if kind in ("closure_call", "indirect_call"):
            # If an argument needs statements, save the selected function
            # before its prelude. A callable may itself be an arbitrary call.
            callee, *args = self._ordered([e.callee, *e.args], transfer=True, first=self.gen_expr)
            return f"({callee})({', '.join(args)})"
        if kind == "fn":
            args_s = ", ".join(self._ordered(e.args, transfer=True))
            return f"{self.fn_py[e.callee.name]}({args_s})"
        if kind == "args_os":
            return "_rp_args_os()"
        if kind == "mem_drop":
            arg = e.args[0]
            code = self.gen_typed_value(arg)
            ty = getattr(arg, "ty", "")
            return self.drops.call(ty, code) if self.needs_drop(ty) else f"_rp_discard({code})"
        if kind == "default":
            return self._default_value(e.default)
        if kind == "mem_take":
            return f"_rp_mem_replace({self._mem_ref(e.args[0])}, {self._default_value(e.default)})"
        if kind == "mem_replace":
            box, value = self._ordered(e.args, transfer=True, first=self._mem_ref)
            return f"_rp_mem_replace({box}, {value})"
        if kind == "mem_swap":
            left = self.save_value(self._mem_ref(e.args[0]), "left")
            right = self.save_value(self._mem_ref(e.args[1]), "right")
            self.emit(f"{left}[0], {right}[0] = {right}[0], {left}[0]")
            return "None"
        args = ", ".join(self._ordered(e.args, transfer=True))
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
        if kind == "unreachable_unchecked":
            return f"_rp_panic('entered an unreachable path', {self.loc(e)})"
        if kind == "char_from_u32":
            return f"_rp_char_from_u32({args})"
        if kind == "char_from_digit":
            return f"_rp_char_from_digit({args})"
        if kind == "string_new":
            return f'(_rp_discard({args}) or "")' if args else '""'
        if kind == "iter_once":
            return f"_rp_iter_once({args}, {self.drops.callback(e.args[0].ty)})"
        if kind == "path_new":
            return f"_RpPath({args})"
        if kind == "file_open":
            return f"_rp_file_open({args}, {self.loc(e)})"
        if kind in ("file_create", "fs_read", "fs_write", "fs_read_to_string",
                    "io_read_to_string", "io_cursor"):
            return f"_rp_{kind}({args})"
        if kind == "io_buf_reader":
            return args
        if kind == "from_utf8_unchecked":
            return f"_rp_unwrap(_rp_from_utf8({args}, {self.loc(e)}), {self.loc(e)})"
        if kind == "from_utf8":
            return f"_rp_from_utf8({args}, {self.loc(e)})"
        if kind == "io_flush":
            return f"_rp_flush({args})"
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
        if kind == "btreemap_new":
            return "_RpBTreeMap()"
        if kind == "hashmap_new":
            return "{}"
        if kind == "hashset_new":
            return "set()"
        if kind in ("box_new", "box_into_inner"):
            return args
        if kind in ("vec_new", "deque_new"):
            empty = "[]" if kind == "vec_new" else "_RpDeque()"
            # Python manages the storage. The capacity expression still runs.
            return f"(_rp_discard({args}) or {empty})" if args else empty
        if kind == "sequence_from_iter":
            source = e.args[0].ty
            source_head, params = type_head(base(source))
            elem = type_head(e.ty)[1][0]
            if is_mut_ref(source) and _boxed_ref(elem):
                values = (f"_rp_value_view({args}, True, False)" if source_head in ("Option", "Result")
                          else f"_rp_iter_mut({args})")
            else:
                values = args
            drop_err = (self.drops.callback(params[1])
                        if source_head == "Result" and not is_ref(source) else "None")
            stream = f"_rp_into_iter({values}, drop_error={drop_err})"
            if self.drops.track_iters:
                return f"_rp_consume({e.from_iter_fn}, {stream})"
            return f"{e.from_iter_fn}({stream})"
        if kind == "deque_from":
            return f"_RpDeque({args})"
        if kind == "enum_variant":
            if isinstance(e.callee, A.Path):
                parts = e.callee.parts
                if len(parts) == 2:
                    return f"{self.variant_cls[(parts[0], parts[1])]}({args})"
                return f"{self.glob_variant_cls[parts[0]]}({args})"
            return f"{self.glob_variant_cls[e.callee.name]}({args})"
        if kind == "from_impl":
            return f"{self.from_conv_py[e.from_key]}({args})"
        if kind == "assoc":
            parts = e.callee.parts
            return f"{self.assoc_py[(parts[0], parts[1])]}({args})"
        if kind == "builtin_fn":
            if e.builtin_fn in ("min", "max"):
                return f"_rp_min_max({args}, {e.builtin_fn == 'max'})"
            return f"{e.builtin_fn}({args})"
        if kind == "vec_from":
            return f"_rp_vec_from({args})"
        raise CompileError(f"internal codegen error: unknown call kind {kind!r}",
                           span=getattr(e, "span", None))

    def _default_value(self, plan):
        kind, name = plan.kind, plan.name
        if kind == "builtin":
            return {"String": "''", "bool": "False", "char": "_RpChar('\\0')",
                    "VecDeque": "_RpDeque()",
                    "Vec": "[]", "Option": "None", "HashSet": "set()", "HashMap": "{}",
                    "PathBuf": "_RpPath()",
                    "BTreeMap": "_RpBTreeMap()", "()": "()", "f32": "0.0", "f64": "0.0"}.get(name, "0")
        if kind == "manual":
            cls = self.struct_py.get(name) or self.enum_py[name]
            return f"{cls}.{trait_attr('Default', 'default')}()"
        if kind == "enum":
            variant = next(it.default_variant for it in self.program.items
                           if isinstance(it, A.EnumDecl) and it.name == name)
            return self.variant_cls[name, variant] + "()"
        args = [self._default_value(elem) for elem in plan.elements]
        if kind == "array":
            return f"[{args[0]} for _ in range({plan.length})]" if args else "[]"
        if kind == "tuple":
            return "(" + ", ".join(args) + ("," if len(args) == 1 else "") + ")"
        if kind == "struct":
            return self.struct_py[name] + "(" + ", ".join(args) + ")"
        raise CompileError(f"cannot construct a default for `{name}`")

    def _value_method(self, e):
        """Lower Option/Result combinators, keeping eager and lazy arguments distinct."""
        name = e.name
        inner, *rest = e.value_args
        error = rest[0] if rest else None

        def drop(ty):
            return self.drops.function(ty) if ty and self.needs_drop(ty) else "None"

        slot = getattr(e, "slot_operation", False)
        if slot:
            first = self._mem_ref if _boxed_ref(e.recv.ty) else self._place_ref
        else:
            first = self.gen_expr
        recv, *args = self._ordered([e.recv, *e.args], transfer=True, first=first)
        arg = args[0] if args else "None"
        if name in ("take", "replace"):
            if name == "replace" and e.temporary_slot and self.needs_drop(inner):
                return f"_rp_replace_temporary({recv}, {arg}, {drop(inner)})"
            value = "None" if name == "take" else f"_RpSome({arg})"
            return f"_rp_mem_replace({recv}, {value})"
        if name == "take_if":
            return f"_rp_option_take_if({recv}, {arg}, {_boxed_ref('&mut ' + inner)})"
        if getattr(e, "returns_slot", False):
            lazy = name.endswith(("_with", "_default"))
            if name.endswith("_default"):
                arg = f"lambda: {self._default_value(e.default)}"
            return (f"_rp_option_insert({recv}, {arg}, {lazy}, "
                    f"{_boxed_ref(e.ty)}, {drop(inner)}, {name == 'insert'})")
        if name in ("and", "or", "xor"):
            return (f"_rp_value_choose({recv}, {arg}, {name!r}, "
                    f"{drop(e.recv.ty)}, {drop(e.args[0].ty)})")
        if name in ("inspect", "inspect_err"):
            return f"_rp_value_inspect({recv}, {arg}, {name == 'inspect_err'})"
        if name in ("as_ref", "as_mut"):
            ok = name == "as_mut" and _boxed_ref("&mut " + inner)
            err = bool(error) and name == "as_mut" and _boxed_ref("&mut " + error)
            return f"_rp_value_view({recv}, {ok}, {err})"
        if name in ("map", "map_err", "and_then"):
            return f"_rp_value_map({recv}, {arg}, {name == 'map_err'}, {name == 'and_then'})"
        if name == "filter":
            return f"_rp_value_filter({recv}, {arg}, {drop(inner)})"
        if name == "or_else":
            return f"_rp_value_or_else({recv}, {arg})"
        if name in ("map_or", "map_or_else", "unwrap_or", "unwrap_or_else", "unwrap_or_default"):
            lazy = name.endswith("_else")
            mapper = args[1] if len(args) == 2 else "None"
            if name == "unwrap_or_default":
                return (f"_rp_unwrap_default({recv}, lambda: {self._default_value(e.default)}, "
                        f"{drop(error)})")
            fallback = arg
            unused = drop(e.ty) if not lazy else "None"
            return (f"_rp_value_default({recv}, {fallback}, {lazy}, {mapper}, "
                    f"{unused}, {drop(error)})")
        if name in ("ok_or", "ok_or_else"):
            return f"_rp_option_ok_or({recv}, {arg}, {name == 'ok_or_else'}, {drop(e.args[0].ty)})"
        if name in ("ok", "err"):
            return f"_rp_result_part({recv}, {name == 'err'}, {drop(inner if name == 'err' else error)})"
        if name in ("is_some_and", "is_none_or", "is_ok_and", "is_err_and"):
            other = inner if name == "is_err_and" else error
            return f"_rp_value_predicate({recv}, {arg}, {name!r}, {drop(other)})"
        if name in ("unwrap_err", "expect_err"):
            return f"_rp_unwrap_err({recv}, {arg}, {self.loc(e)}, {drop(inner)})"
        if name == "zip":
            other = unwrap_generic(e.args[0].ty, "Option")
            return f"_rp_option_zip({recv}, {arg}, {drop(inner)}, {drop(other)})"
        if name == "flatten":
            return f"_rp_value_map({recv}, lambda x: x, False, True)"
        if name == "transpose":
            return f"_rp_transpose({recv})"
        if name in ("iter", "iter_mut", "into_iter"):
            if name == "iter_mut" and _boxed_ref("&mut " + inner):
                recv = f"_rp_value_view({recv}, True, False)"
            if name == "into_iter":
                return f"_rp_into_iter({recv}, {drop(inner)}, {drop(error)})"
            return f"_rp_into_iter({recv})"
        if name in ("copied", "cloned"):
            return f"_rp_value_copy({recv}, {name == 'cloned'}, {_boxed_ref(inner)})"
        if name == "unwrap":
            return f"_rp_unwrap({recv}, {self.loc(e)})"
        if name == "expect":
            return f"_rp_expect({recv}, {arg}, {self.loc(e)})"
        if name == "clone":
            return f"_rp_clone({recv})"
        if name == "is_none":
            return f"({recv} is None)"
        cls = {"is_some": "_RpSome", "is_ok": "_RpOk", "is_err": "_RpErr"}[name]
        return f"isinstance({recv}, {cls})"

    def _order_variants(self):
        order = self.program.ordering_type
        return "(" + ", ".join(self.variant_cls[order, v] for v in VARIANTS) + ")"

    def _sequence_method(self, e, recv, args, elem):
        name = e.name
        if name in ("binary_search", "binary_search_by_key"):
            return f"_rp_binary_search({recv}, {args})"
        if name == "binary_search_by":
            return f"_rp_binary_search_by({recv}, {args})"
        if name == "partition_point":
            return f"_rp_partition_point({recv}, {args})"
        if name == "is_sorted":
            return f"_rp_is_sorted({recv})"
        if name in ("is_sorted_by", "is_sorted_by_key"):
            key = "compare" if name == "is_sorted_by" else "key"
            return f"_rp_is_sorted({recv}, {key}={args})"
        boxed = name.endswith("_mut") and _boxed_ref("&mut " + elem)
        if name in ("get", "get_mut", "first", "last", "first_mut", "last_mut"):
            if name.startswith("first"):
                args = "0"
            if name.startswith("last"):
                return f"_rp_get_last({recv}, {boxed})"
            return f"_rp_get_item({recv}, {args}, {boxed})"
        if name in ("split_first", "split_last", "split_first_mut", "split_last_mut"):
            return f"_rp_split_end({recv}, {'last' in name}, {boxed})"
        if name in ("as_chunks", "as_rchunks"):
            return f"_rp_as_chunks({recv}, {e.chunk_width}, {name == 'as_rchunks'}, {self.loc(e)})"
        if name in ("windows", "chunks", "chunks_exact", "chunks_mut", "chunks_exact_mut"):
            return f"_rp_chunks({recv}, {args}, {name!r}, {self.loc(e)})"
        if name in ("as_slice", "as_mut_slice"):
            return f"_rp_slice({recv}, None, None, False)"
        if name == "contains":
            return f"_rp_contains({recv}, {args})"
        if name == "insert":
            return f"_rp_vec_insert({recv}, {args}, {self.loc(e)})"
        if name in ("remove", "swap_remove"):
            return f"_rp_vec_remove({recv}, {args}, {name == 'swap_remove'}, {self.loc(e)})"
        if name == "append":
            return f"_rp_vec_append({recv}, {args})"
        if name == "split_off":
            return f"_rp_split_off({recv}, {args}, {self.loc(e)})"
        if name in ("truncate", "resize", "retain", "retain_mut", "dedup"):
            drop = self.drops.function(elem) if self.needs_drop(elem) else "None"
            if name == "dedup":
                return f"_rp_vec_dedup({recv}, {drop})"
            if name.startswith("retain"):
                return f"_rp_vec_retain({recv}, {args}, {boxed}, {drop})"
            return f"_rp_vec_{name}({recv}, {args}, {drop})"
        return None

    def _iterator_method(self, e, recv, args):
        """Keep ownership independent of the adapter's output item type."""
        name = e.name
        drop = self.drops.callback
        item_drop = drop(e.iterator_item)
        if is_ref(e.recv.ty) and getattr(e, "by_value", False):
            recv = f"_RpByRef({recv})"
        elif (getattr(e, "by_value", False) and type_head(e.recv.ty)[0] in self.drops.custom_iters
              and self.needs_drop(e.recv.ty)):
            recv = f"_RpOwnedCursor({recv}, {drop(e.recv.ty)})"

        def consume(fn, params=""):
            rest = f", {params}" if params else ""
            if self.drops.track_iters:
                return f"_rp_consume({fn}, {recv}{rest})"
            return f"{fn}({recv}{rest})"

        if name == "size_hint":
            return f"_rp_size_hint({recv})"
        if name == "peekable":
            return f"_RpPeekable({recv}, {item_drop})"
        if name == "fuse":
            return f"_RpFuse({recv})"
        if name in ("peek", "peek_mut"):
            boxed = name == "peek_mut" and _boxed_ref("&mut " + e.iterator_item)
            return f"({recv})._rp_peek({boxed})"
        if name in ("next_if", "next_if_eq"):
            return f"({recv})._rp_next_if({args}, {name == 'next_if_eq'})"
        if name == "map_while":
            return f"_RpMapWhile({recv}, {args})"
        if name in ("min", "max", "min_by", "max_by", "min_by_key", "max_by_key"):
            cmp_arg = "compare=" if name in ("min_by", "max_by") else ""
            return consume("_rp_iter_extreme", f"{name.startswith('max')}, "
                           f"{cmp_arg}{args or 'None'}, drop={item_drop}")
        if name in ("sum", "product"):
            bits, sign = _INT_SPEC.get(base(e.ty), (0, False))
            return consume("_rp_reduce_number", f"{name == 'product'}, {bits}, {sign}, {self.loc(e)}")
        if name in ("copied", "cloned"):
            fn = "_rp_cp" if name == "copied" else "_rp_clone"
            return f"_rp_map({recv}, {fn})"
        if name in ("take_while", "skip_while"):
            return f"_rp_while({recv}, {args}, {name == 'skip_while'}, {item_drop})"
        if name == "step_by":
            return f"_rp_step_by({recv}, {args}, {self.loc(e)}, {item_drop})"
        if name in ("flat_map", "flatten"):
            inner = unwrap_generic(e.ty, "Iter")
            parts = unwrap_generic_args(e.flatten_source, "Result")
            err = parts[1] if parts else None
            return f"_rp_flatten({recv}, {args or 'None'}, {drop(inner)}, {drop(err)})"
        if name == "rev":
            return f"_rp_rev({recv}, {item_drop})"
        if name in ("inspect", "filter", "skip"):
            return f"_rp_{name}({recv}, {args}, {item_drop})"
        if name in ("chain", "zip", "eq"):
            ty = e.args[0].ty
            head, parts = type_head(base(ty))
            right = args
            if is_mut_ref(ty) and (self.drops.iterator(base(ty)) or head in self.drops.custom_iters):
                right = f"_RpByRef({right})"
            elif head in self.drops.custom_iters and self.needs_drop(ty):
                right = f"_RpOwnedCursor({right}, {drop(ty)})"
            elif head == "Result" and not is_ref(ty):
                right = f"_rp_into_iter({right}, {drop(e.other_item)}, {drop(parts[1])})"
            if name == "chain":
                return f"_rp_chain({recv}, {right}, {drop(e.other_item)})"
            params = f"{right}, {item_drop}, {drop(e.other_item)}"
            if name == "eq":
                return consume("_rp_iter_eq", params)
            return f"_rp_zip({recv}, {params})"
        if name == "scan":
            state_ty = e.args[0].ty
            boxed = _boxed_ref("&mut " + state_ty)
            return f"_rp_scan({recv}, {args}, {drop(state_ty)}, {boxed})"
        if name == "find":
            return f"_rp_iter_find({recv}, {args}, {item_drop})"
        if name in ("all", "any", "find_map", "position"):
            return f"_rp_iter_{name}({recv}, {args})"
        if name == "last":
            return consume("_rp_iter_last", item_drop)
        if name == "count":
            return consume("_rp_count", item_drop)
        if name in ("reduce", "for_each"):
            return consume("_rp_iter_" + name, args)
        if name == "fold":
            return consume("_rp_fold", args)
        if name == "collect":
            finish = getattr(e, "from_iter_fn", None) or "_rp_collect"
            if getattr(e, "collect_wrapper", None):
                return (f"_rp_collect_try({recv}, {e.collect_wrapper == 'Result'}, "
                        f"{finish}, {drop(e.success_type)})")
            return consume(finish)
        if name in ("map", "filter_map", "enumerate", "take", "cycle"):
            return f"_rp_{name}({recv}{', ' + args if args else ''})"
        raise CompileError(f"unhandled iterator method `{name}`", span=e.span)

    def gen_method(self, e):
        if getattr(e, "value_kind", None):
            return self._value_method(e)
        kind = getattr(e, "call_kind", None)
        name = e.name
        if kind == "range_contains":
            r = e.recv
            start, end, value = self._ordered([r.start, r.end, e.args[0]])
            return f"_rp_range_contains({start}, {end}, {r.inclusive}, {value})"
        if kind == "str_mutation":
            first = self._raw_expr if _boxed_ref(e.recv.ty) else self._place_ref
            slot, *values = self._ordered([e.recv, *e.args], first=first)
            if name == "pop":
                return f"_rp_string_pop({slot})"
            if name == "clear":
                return f"_rp_string_clear({slot})"
            if name == "truncate":
                return f"_rp_string_truncate({slot}, {values[0]}, {self.loc(e)})"
            return f"_rp_string_push({slot}, {values[0]})"
        if getattr(e, "reader_slice", False):
            slot, dest = self._ordered([e.recv, *e.args], transfer=True, first=self._place_ref)
            return f"_rp_slice_read({slot}, {dest}, {name!r})"
        if kind == "builtin" and name in ("range", "range_mut"):
            r = e.args[0]
            recv, start, end = self._ordered([e.recv, r.start, r.end])
            view = f"_rp_slice({recv}, {start}, {end}, {r.inclusive}, {self.loc(e)})"
            if name == "range_mut" and _boxed_ref(unwrap_generic(e.ty, "Iter")):
                return f"_rp_iter_mut({view})"
            return f"_rp_iter({view})"
        if (name in ("get", "get_mut") and kind == "builtin" and len(e.args) == 1
                and isinstance(e.args[0], A.Range)):
            r = e.args[0]
            recv, start, end = self._ordered([e.recv, r.start, r.end])
            return f"_rp_get_range({recv}, {start}, {end}, {r.inclusive})"
        if name == "drain" and kind not in ("method", "trait_method"):
            if len(e.args) == 1 and isinstance(e.args[0], A.Range):
                r = e.args[0]
                recv, start, end = self._ordered([e.recv, r.start, r.end])
                if r.inclusive and r.end is not None:
                    end = f"({end}) + 1"
                drop = self.drops.callback(unwrap_generic(e.ty, "Iter"))
                return f"_rp_iter(_rp_vec_drain({recv}, {start}, {end}, {self.loc(e)}), {drop})"
        borrow = (kind == "builtin" and not getattr(e, "by_value", False)
                  and name in ("next", "nth", "all", "any", "find", "find_map", "position",
                               "iter", "iter_mut", "by_ref", "peek", "peek_mut", "next_if", "next_if_eq", "size_hint"))
        first = self._borrow_temporary if borrow else self.gen_expr
        if (getattr(e, "iterator_method", False) and getattr(e, "by_value", False)
                and not is_ref(e.recv.ty) and self.needs_drop(e.recv.ty)):
            # A later operand may propagate an error before this adapter
            # takes ownership. Protect the receiver just like an argument.
            first = None
        recv, *args_list = self._ordered([e.recv, *e.args], transfer=True, first=first)
        args = ", ".join(args_list)
        if kind == "path_method":
            return f"({recv}).{name}({args})"
        if kind == "generic_into_iter":
            return f"_rp_into_iter({recv})"
        if kind == "option_conversion":
            return f"_rp_into_option({recv})"
        if kind == "capacity_hint":
            return f"_rp_discard(({recv}, {args}))"
        if kind == "slice_view":
            return f"_rp_as_slice({recv})"
        if kind == "slice_to_vec":
            return f"_rp_to_vec({recv})"
        if kind == "string_conversion" or getattr(e, "string_view", False):
            return recv
        if kind == "os_str":
            return f"_RpSome({recv})"
        if kind in ("method", "trait_method"):
            if getattr(e, "recv_copy", False):
                recv = f"_rp_cp({recv})"
            if kind == "trait_method":
                attr = trait_attr(e.trait_name, name)
            else:
                attr = self.method_attr.get((getattr(e, "method_target", None), name), sanitize(name))
            return f"{recv}.{attr}({args})"
        if kind == "ordering":
            if name in PREDICATES:
                return f"(({recv})._rp_discriminant {PREDICATES[name]} 0)"
            if name in ("then", "then_with"):
                return f"_rp_order_then({recv}, {args}, {name == 'then_with'})"
            if name == "reverse":
                return f"_rp_order_reverse({recv}, {self._order_variants()})"
            return f"_rp_compare({recv}, {args}, {self._order_variants()}, {name == 'partial_cmp'})"
        if getattr(e, "io_iterator", False):
            return f"_rp_io_{name}({recv})"
        if name == "lock":
            return recv
        if getattr(e, "identity_iterator", False):
            return recv
        if getattr(e, "call_kind", None) == "formatter":
            return f"{recv}.{name}({args})"
        if name == "write_all":
            return f"_rp_write_all({recv}, {args})"
        if getattr(e, "iterator_method", False):
            return self._iterator_method(e, recv, args)
        if name == "push":
            return f"{recv}.append({args})"
        if name == "pop":
            return f"_rp_vec_pop({recv})"
        if name == "len":
            if base(getattr(e.recv, "ty", "")) in ("str", "String", "Cow<str>"):
                return f"len({recv}.encode('utf-8'))"
            return f"len({recv})"
        receiver_ty = base(getattr(e.recv, "ty", ""))
        collection, params = type_head(receiver_ty)
        if collection in ("BTreeMap", "HashMap"):
            if name == "get_mut":
                return f"_rp_map_get_mut({recv}, {args}, {_boxed_ref('&mut ' + params[1])})"
            if name in ("get", "insert", "remove"):
                return f"_rp_map_{name}({recv}, {args})"
            if name in ("keys", "values", "values_mut"):
                boxed = _boxed_ref("&mut " + params[1])
                return f"_rp_map_view({recv}, {name!r}, {collection == 'BTreeMap'}, {boxed})"
            if name == "contains_key":
                return f"(_rp_key({args}) in {recv})"
        if collection == "HashSet" and name == "remove":
            return f"_rp_set_remove({recv}, {args})"
        if collection == "VecDeque":
            if name in ("push_front", "push_back"):
                method = "appendleft" if name == "push_front" else "append"
                return f"{recv}.{method}({args})"
            if name in ("pop_front", "pop_back"):
                return f"_rp_deque_pop({recv}, {name == 'pop_front'})"
            if name in ("front", "back", "front_mut", "back_mut"):
                boxed = name.endswith("_mut") and _boxed_ref("&mut " + params[0])
                if name.startswith("front"):
                    return f"_rp_get_item({recv}, 0, {boxed})"
                return f"_rp_get_last({recv}, {boxed})"
            if name in ("remove", "swap_remove_front", "swap_remove_back"):
                return f"_rp_deque_remove({recv}, {args}, {name!r})"
            if name in ("retain", "retain_mut"):
                drop = self.drops.function(params[0]) if self.needs_drop(params[0]) else "None"
                boxed = name.endswith("_mut") and _boxed_ref("&mut " + params[0])
                return f"_rp_deque_retain({recv}, {args}, {boxed}, {drop})"
            if name == "make_contiguous":
                return f"_rp_slice({recv}, None, None, False)"
        if collection in ("Vec", "VecDeque") or receiver_ty.startswith("["):
            element = (params[0] if collection in ("Vec", "VecDeque") else
                       slice_elem(receiver_ty) or array_parts(receiver_ty)[0])
            seq = self._sequence_method(e, recv, args, element)
            if seq is not None:
                return seq
        if name == "is_empty":
            return f"(len({recv}) == 0)"
        if name == "clear":
            ty = base(getattr(e.recv, "ty", ""))
            if self.needs_drop(ty):
                return self.drops.call(ty, f"_rp_take_contents({recv})")
            return f"{recv}.clear()"
        if name == "clone":
            return f"_rp_clone({recv})"
        if name == "as_str":
            return recv
        if name == "to_string":
            if base(e.recv.ty) == "f32":
                return f"_rp_float_text({recv}, 'f32')"
            return f"_rp_to_string({recv})"
        if name == "repeat":
            return f"_rp_repeat({recv}, {args})"
        if name == "is_ascii_digit":
            return f"_rp_is_ascii_digit({recv})"
        if name in ("is_alphabetic", "is_alphanumeric", "is_numeric", "is_uppercase", "is_lowercase"):
            return f"_rp_char_{name}({recv})"
        if name == "to_digit":
            return f"_rp_to_digit({recv}, {args})"
        if name == "chars":
            return f"_rp_chars({recv})"
        if name == "as_bytes":
            return f"_rp_as_bytes({recv})"
        if name == "bytes":
            return f"_rp_bytes_iter({recv})"
        if name == "char_indices":
            return f"_rp_char_indices({recv})"
        if name in ("find", "rfind"):
            return f"_rp_{name}({recv}, {args})"
        if name == "unsigned_abs":
            return f"abs({recv})"
        if name == "div_ceil":
            return f"_rp_div_ceil({recv}, {args}, {self.loc(e)})"
        if name == "is_multiple_of":
            return f"_rp_is_multiple_of({recv}, {args})"
        if name == "is_ascii":
            if base(e.recv.ty) == "u8":
                return f"({recv} < 128)"
            return f"_rp_char_is_ascii({recv})"
        if name == "is_ascii_alphabetic":
            return f"_rp_char_is_ascii_alpha({recv})"
        if name == "is_ascii_alphanumeric":
            return f"_rp_char_is_ascii_alnum({recv})"
        if name == "is_ascii_uppercase":
            return f"_rp_char_is_ascii_upper({recv})"
        if name == "is_ascii_lowercase":
            return f"_rp_char_is_ascii_lower({recv})"
        if name == "is_ascii_hexdigit":
            return f"_rp_char_is_ascii_hex({recv})"
        if name == "is_ascii_whitespace":
            return f"_rp_char_is_ascii_ws({recv})"
        if name == "is_ascii_punctuation":
            return f"_rp_char_is_ascii_punct({recv})"
        if name in ("len_utf8", "len_utf16"):
            return f"_rp_char_{name}({recv})"
        if name == "is_whitespace":
            return f"_rp_char_is_whitespace({recv})"
        if name == "is_control":
            return f"_rp_char_is_control({recv})"
        if name in ("iter", "into_iter", "iter_mut"):
            if ((name == "iter_mut" or getattr(e, "borrowed_iterator", False))
                    and _boxed_ref(unwrap_generic(e.ty, "Iter"))):
                return f"_rp_iter_mut({recv})"
            recv_head = type_head(base(getattr(e.recv, "ty", "")))[0]
            drop = self.drops.callback(unwrap_generic(e.ty, "Iter")) if name == "into_iter" else "None"
            if recv_head in ("BTreeMap", "HashMap"):
                return f"_rp_map_iter({recv}, sorted_keys={recv_head == 'BTreeMap'}, drop={drop})"
            if drop != "None":
                return f"_rp_iter({recv}, {drop})"
            return f"_rp_iter({recv})"
        if name == "raw_os_error":
            return f"{recv}.raw_os_error()"
        if name == "flush":
            return f"_rp_flush({recv})"
        if name == "is_char_boundary":
            return f"_rp_is_char_boundary({recv}.encode('utf-8'), {args})"
        if name in ("split_at", "split_at_checked") and base(e.recv.ty) in ("str", "String"):
            return f"_rp_str_split_at({recv}, {args}, {name == 'split_at_checked'}, {self.loc(e)})"
        if name in ("split_at", "split_at_mut"):
            return f"_rp_split_at_mut({recv}, {args}, {self.loc(e)})"
        if name == "to_vec":
            return f"_rp_to_vec({recv})"
        if name == "read_to_end":
            return f"_rp_file_read_to_end({recv}, {args}, {self.loc(e)})"
        if name == "read_to_string":
            return f"_rp_file_read_to_string({recv}, {args})"
        if name == "read_line":
            return f"_rp_read_line({recv}, {args})"
        if name in ("sort", "sort_unstable"):
            return f"_rp_sort({recv})"
        if name in ("sort_by", "sort_unstable_by"):
            return f"_rp_sort_by({recv}, {args})"
        if name in ("sort_by_key", "sort_unstable_by_key", "sort_by_cached_key"):
            return f"_rp_sort({recv}, {args})"
        if name == "reverse":
            return f"{recv}.reverse()"
        if name == "swap":
            return f"_rp_slice_swap({recv}, {args}, {self.loc(e)})"
        if name in ("rotate_left", "rotate_right"):
            return f"_rp_rotate({recv}, {args}, {name == 'rotate_right'}, {self.loc(e)})"
        if name == "entry":
            return f"_rp_entry({recv}, {args})"
        if name in ("or_insert", "or_insert_with", "or_default"):
            if name == "or_default":
                name = "or_insert_with"
                args = "lambda: " + self._default_value(e.default)
            elif name == "or_insert" and self.needs_drop(e.args[0].ty):
                args += ", " + self.drops.function(e.args[0].ty)
            result = f"{recv}.{name}({args})"
            return result if _boxed_ref(e.ty) else result + "[0]"
        if name == "and_modify":
            value = type_head(e.ty)[1][-1]
            return f"{recv}.and_modify({args}, {_boxed_ref('&mut ' + value)})"
        if name == "drain":
            drop = self.drops.callback(unwrap_generic(e.ty, "Iter"))
            return f"_rp_iter(_rp_vec_drain({recv}, None, None, {self.loc(e)}), {drop})"
        if name == "extend":
            return f"_rp_vec_extend({recv}, {args}, {getattr(e, 'extend_copied', False)})"
        if name == "insert" and type_head(base(getattr(e.recv, "ty", "")))[0] == "HashSet":
            return f"_rp_set_insert({recv}, {args})"
        if name == "join":
            return f"_rp_join({recv}, {args})"
        if name == "and_then":
            return f"_rp_and_then({recv}, {args})"
        if name == "ok":
            return f"_rp_result_ok({recv})"
        if name == "ok_or":
            return f"_rp_option_ok_or({recv}, {args})"
        if name == "unwrap_or_else":
            recv_head = type_head(base(getattr(e.recv, "ty", "")))[0]
            if recv_head == "Result":
                return f"_rp_result_unwrap_or_else({recv}, {args})"
            return f"_rp_option_unwrap_or_else({recv}, {args})"
        if name == "into_string":
            return f"_rp_into_string({recv})"
        if name == "into_inner":
            return recv
        if name in ("wrapping_add", "wrapping_sub", "wrapping_mul"):
            op = {"wrapping_add": "+", "wrapping_sub": "-", "wrapping_mul": "*"}[name]
            ty = base(getattr(e.recv, "ty", ""))
            if self.release and ty in _INT_SPEC:
                return self._wrap_expression(ty, f"({recv}) {op} ({args})")
            bits, signed = _INT_PARSE_SPEC.get(ty, (64, True))
            return f"_rp_wrap_int(({recv}) {op} ({args}), {bits}, {'True' if signed else 'False'})"
        if name in ("saturating_add", "saturating_sub", "saturating_mul", "saturating_neg"):
            fam = name.split("_", 1)[1]
            bits, signed = _INT_PARSE_SPEC.get(base(getattr(e.recv, "ty", "")), (64, True))
            sg = "True" if signed else "False"
            if fam == "neg":
                return f"_rp_saturating_int({recv}, 0, {bits}, {sg}, 'neg')"
            return f"_rp_saturating_int({recv}, {args}, {bits}, {sg}, '{fam}')"
        if name.startswith("checked_") and name.split("_", 1)[1] in ("add", "sub", "mul", "div", "rem", "neg"):
            fam = name.split("_", 1)[1]
            bits, signed = _INT_PARSE_SPEC.get(base(getattr(e.recv, "ty", "")), (64, True))
            sg = "True" if signed else "False"
            if fam == "neg":
                return f"_rp_checked_int({recv}, 0, {bits}, {sg}, 'neg')"
            return f"_rp_checked_int({recv}, {args}, {bits}, {sg}, '{fam}')"
        if name.startswith("overflowing_") and name.split("_", 1)[1] in ("add", "sub", "mul", "div", "rem", "neg"):
            fam = name.split("_", 1)[1]
            bits, signed = _INT_PARSE_SPEC.get(base(getattr(e.recv, "ty", "")), (64, True))
            sg = "True" if signed else "False"
            if fam == "neg":
                return f"_rp_overflowing_int({recv}, 0, {bits}, {sg}, 'neg')"
            return f"_rp_overflowing_int({recv}, {args}, {bits}, {sg}, '{fam}')"
        if name == "wrapping_neg":
            ty = base(getattr(e.recv, "ty", ""))
            if self.release and ty in _INT_SPEC:
                return self._wrap_expression(ty, f"-({recv})")
            bits, signed = _INT_PARSE_SPEC.get(ty, (64, True))
            return f"_rp_wrap_int(-({recv}), {bits}, {'True' if signed else 'False'})"
        if name == "nth":
            drop = self.drops.callback(unwrap_generic(e.ty, "Option"))
            return f"_rp_nth({recv}, {args}, {self.loc(e)}, {drop})"
        if name == "next":
            return f"_rp_next({recv}, {self.loc(e)})"
        if name == "unwrap":
            return f"_rp_unwrap({recv}, {self.loc(e)})"
        if name == "expect":
            return f"_rp_expect({recv}, {args}, {self.loc(e)})"
        if name == "unwrap_or":
            return f"_rp_unwrap_or({recv}, {args})"
        if name == "is_some":
            return f"isinstance({recv}, _RpSome)"
        if name == "is_none":
            return f"({recv} is None)"
        if name == "is_ok":
            return f"isinstance({recv}, _RpOk)"
        if name == "is_err":
            return f"isinstance({recv}, _RpErr)"
        if name == "sqrt":
            return f"_rp_fsqrt({recv})"
        if name == "abs":
            if base(getattr(e.recv, "ty", "")) in _INT_SPEC:
                return f"_rp_iabs({recv}, {self.loc(e)})"
            return f"_rp_fabs({recv})"
        if name == "pow":
            return f"_rp_ipow({recv}, {args}, {self.loc(e)})"
        if name in ("min", "max") and base(getattr(e.recv, "ty", "")) in _INT_SPEC:
            return f"{name}({recv}, {args})"
        if name in ("floor", "ceil", "round", "round_ties_even", "trunc"):
            return f"_rp_integral_float({recv}, {name!r})"
        if name == "powi":
            return f"_rp_fpowi({recv}, {args})"
        if name == "lines":
            return f"_rp_lines({recv})"
        if name in ("split_whitespace", "split_ascii_whitespace"):
            return f"_rp_words({recv}, {name == 'split_ascii_whitespace'})"
        if name in ("split_once", "rsplit_once"):
            return f"_rp_split_once({recv}, {args}, {name == 'rsplit_once'})"
        if name in ("strip_prefix", "strip_suffix"):
            return f"_rp_strip({recv}, {args}, {name == 'strip_suffix'})"
        if name in ("trim", "trim_start", "trim_end"):
            method = {"trim": "strip", "trim_start": "lstrip", "trim_end": "rstrip"}[name]
            return f"{recv}.{method}()"
        if name == "to_uppercase":
            return f"{recv}.upper()"
        if name == "to_lowercase":
            return f"{recv}.lower()"
        if name == "contains":
            if type_head(base(getattr(e.recv, "ty", "")))[0] == "HashSet":
                return f"_rp_set_contains({recv}, {args})"
            return f"_rp_contains({recv}, {args})"
        if name == "starts_with":
            return f"{recv}.startswith({args})"
        if name == "ends_with":
            return f"{recv}.endswith({args})"
        if name in ("split", "rsplit", "split_terminator", "rsplit_terminator", "split_inclusive"):
            return f"_rp_split({recv}, {args}, {name!r})"
        if name == "matches":
            return f"_rp_matches({recv}, {args})"
        if name == "replace":
            return f"{recv}.replace({args})"
        if name == "parse":
            ty = base(getattr(e, "ty", ""))
            head, targs = type_head(ty)
            target = targs[0] if head == "Result" and targs else ""
            if target in ("bool", "char", "String", "f32", "f64"):
                return f"_rp_parse_scalar({recv}, {target!r})"
            bits, signed = _INT_PARSE_SPEC.get(target, (64, True))
            return f"_rp_parse_int({recv}, {bits}, {'True' if signed else 'False'})"
        raise CompileError(f"internal codegen error: unhandled method `{name}`",
                           span=getattr(e, "span", None))

    @staticmethod
    def _debug_type(ty):
        """Encode the type information Python values alone cannot preserve."""
        ty = base(ty)
        if ty == "()":
            return ty
        if is_tuple(ty):
            children = tuple_elems(ty)
        elif ty.startswith("["):
            children = [(array_parts(ty) or (ty[1:-1],))[0]]
        else:
            children = type_head(ty)[1]
        if not children:
            return ty
        return tuple(CodeGen._debug_type(t) for t in children)

    def _format_parts(self, e, explicit_nodes):
        nodes = explicit_nodes + e.format_captures
        parts = []
        for field in e.format_plan.parts:
            if isinstance(field, str):
                parts.append(field)
                continue
            i, options = field
            ty = base(nodes[i].ty)
            if options[-1].endswith("?"):
                ty = self._debug_type(ty)
            # Keep the common cases short in the standalone source.
            if options[:-1] == (" ", "", "", False, False, None, None):
                parts.append((i, options[-1], ty))
            else:
                parts.append((i, options[-1], ty, *options[:-1]))
        return tuple(parts), self._ordered(nodes)

    @staticmethod
    def _plain_format(parts, arguments):
        """A verified plan of primitive displays can use Python's own formatter.

        Rebuild only numeric fields. Escape the literal text, including Rust
        braces, and keep arguments in source order even for repeated fields.
        """
        if not arguments:
            return repr("".join(parts))
        template = []
        values = list(arguments)
        boolean = set()
        for part in parts:
            if isinstance(part, str):
                template.append(part.replace("{", "{{").replace("}", "}}"))
                continue
            if len(part) != 3:
                return None
            i, spec, ty = part
            if spec not in ("", "?"):
                return None
            if ty == "bool":
                boolean.add(i)
            elif ty not in _INT_SPEC and (spec or ty not in ("str", "String", "char")):
                return None
            template.append("{" + str(i) + "}")
        for i in boolean:
            values[i] = f"('true' if {values[i]} else 'false')"
        if template == ["{0}"] and len(values) == 1:
            return f"str({values[0]})"
        return f"{''.join(template)!r}.format({', '.join(values)})"

    def gen_write_macro(self, e):
        target = (self._place_ref(e.target) if getattr(e, "borrow_target", False)
                  else self._raw_expr(e.target))
        fn = "_rp_writeln" if e.newline else "_rp_write"
        text = "''"
        if e.fmt is not None:
            new_fmt, arg_list = self._format_parts(e, e.args)
            text = self._plain_format(new_fmt, arg_list)
            if text is None:
                text = f"_rp_format({new_fmt!r}" + "".join(", " + a for a in arg_list) + ")"
        if unwrap_generic(base(e.target.ty), "Vec") is not None:
            fn = "_rp_write_all"
            if e.newline:
                text += " + '\\n'"
        return f"{fn}({target}, {text})"

    def gen_macro(self, e):
        if e.debug_only and self.release:
            return "None"
        n = e.name
        loc = self.loc(e)
        if n == "matches":
            val = self.gen_expr(e.args[0])
            tmp = self.fresh("mch")
            self.emit(f"{tmp} = {val}")
            cond, _binds = self.gen_pattern(e.args[1], tmp)
            return f"({cond})"
        if n in ("assert", "assert_eq", "assert_ne"):
            count = 1 if n == "assert" else 2
            operands = self._ordered(e.args[:count])
            helper = "_rp_" + n
            if e.fmt is None:
                return f"{helper}({', '.join(operands)}, None, {loc})"
            # Formatting arguments (including blocks and calls) are lazy.
            values = [self.save_value(v, "assert") for v in operands]
            if n == "assert":
                failure = "not " + values[0]
            else:
                op = "!=" if n == "assert_eq" else "=="
                failure = f"{values[0]} {op} {values[1]}"
            self.emit(f"if {failure}:")
            self.ind += 1
            fmt, args = self._format_parts(e, e.args[count:])
            msg = f"_rp_format({fmt!r}" + "".join(", " + a for a in args) + ")"
            self.emit(f"{helper}({', '.join(values)}, {msg}, {loc})")
            self.ind -= 1
            return "None"
        if n in ("println", "print", "eprintln", "eprint", "format", "panic", "unreachable"):
            if n in ("panic", "unreachable") and e.fmt is None:
                msg = "explicit panic" if n == "panic" else "internal error: entered unreachable code"
                return f"_rp_panic({msg!r}, {loc})"
            new_fmt, arg_list = self._format_parts(e, e.args)
            text = self._plain_format(new_fmt, arg_list)
            if text is not None:
                if n in ("panic", "unreachable"):
                    return f"_rp_panic({text}, {loc})"
                if n == "format":
                    return text
                stream = "stderr" if n.startswith("e") else "stdout"
                end = "\\n" if n.endswith("ln") else ""
                return f"print({text}, end='{end}', file=_rp_sys.{stream})"
            arg_suffix = "".join(", " + a for a in arg_list)
            if n == "println":
                return f"_rp_println({new_fmt!r}{arg_suffix})"
            if n == "print":
                return f"_rp_print({new_fmt!r}{arg_suffix})"
            if n == "eprintln":
                return f"_rp_eprintln({new_fmt!r}{arg_suffix})"
            if n == "eprint":
                return f"_rp_eprint({new_fmt!r}{arg_suffix})"
            if n == "format":
                return f"_rp_format({new_fmt!r}{arg_suffix})"
            return f"_rp_panic(_rp_format({new_fmt!r}{arg_suffix}), {loc})"
        if n == "vec":
            if e.repeat:
                value, count = self._ordered(e.args, transfer=True)
                elem = e.args[0].ty
                drop = self.drops.function(elem) if self.needs_drop(elem) else "None"
                return f"_rp_vec_repeat({value}, {count}, {drop})"
            return "[" + ", ".join(self._ordered(e.args, transfer=True)) + "]"
        raise CompileError(f"internal codegen error: unhandled macro `{n}!`",
                           span=getattr(e, "span", None))
