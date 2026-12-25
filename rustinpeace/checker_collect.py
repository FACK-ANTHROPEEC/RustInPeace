"""Item collection for the checker: structs, enums, traits, impls, uses.

Runs before function bodies are checked and builds every symbol table the
other mixins read (`fns`, `methods`, `structs`, `enums`, `traits`, ...).
Also evaluates `const` items and normalizes const-named array lengths in types.
"""
from . import ast_nodes as A
from . import checker_types as _ct
from . import types as _ir
from .diagnostics import CompileError, Label
from .checker_types import (
    BUILTIN_BOUNDS, COPY_PRIMS, FnInfo, array_parts, base, compat, fn_bound_type, fn_type_parts, is_fn_bound, is_float,
    is_fn_type, is_int, is_numeric, is_tuple, mentions_typevar, normalize_type_alias, slice_elem,
    split_args, subst_assoc, subst_type, tuple_elems, type_head, unknown,
)


def _const_wrap(v, bits, signed):
    m = 1 << bits
    v &= m - 1
    if signed and v >= (1 << (bits - 1)):
        v -= m
    return v


class _ConstReturn(Exception):
    def __init__(self, value):
        self.value = value


class _ConstBreak(Exception):
    pass


class CollectMixin:
    EXTRA_BUILTIN_BOUNDS = ("Display", "Hash", "IntoIterator")

    MINI_STD = {
        ("std", "cmp", "max"), ("std", "cmp", "min"), ("std", "cmp", "Reverse"),
        ("std", "vec"), ("std", "vec", "Vec"), ("std", "vec", "IntoIter"),
        ("std", "mem"), ("std", "mem", "swap"), ("std", "mem", "drop"),
        ("std", "iter"), ("std", "iter", "once"), ("std", "iter", "Once"),
        ("std", "iter", "IntoIterator"),
        ("std", "fs", "File"),
        ("std", "fmt", "Display"),
        ("std", "hash", "Hash"),
        ("std", "io"),
        ("std", "io", "Read"),
        ("std", "io", "Write"),
        ("std", "io", "BufRead"),
        ("std", "io", "BufReader"),
        ("std", "io", "stdin"),
        ("std", "io", "stdout"),
        ("std", "io", "stderr"),
        ("std", "io", "Error"),
        ("std", "process"),
        ("std", "process", "exit"),
        ("std", "env"),
        ("std", "env", "args"),
        ("std", "collections", "HashMap"),
        ("std", "collections", "BTreeMap"),
        ("std", "collections", "HashSet"),
        ("std", "collections", "hash_map", "HashMap"),
        ("std", "collections", "btree_map", "BTreeMap"),
        ("std", "collections", "hash_set", "HashSet"),
    }

    # ------------------------------------------------------ const / static
    def norm_type(self, t):
        """Resolve const names used as array lengths: `[Planet;N]` -> `[Planet;5]`.

        Handles nested arrays (`[[bool; N]; M]`) and slice types `[T]`."""
        if not t:
            return t
        t = normalize_type_alias(t)
        if "[" not in t:
            return t
        out = []
        i = 0
        while i < len(t):
            ch = t[i]
            if ch != "[":
                out.append(ch)
                i += 1
                continue
            depth = 1
            j = i + 1
            while j < len(t) and depth:
                if t[j] == "[":
                    depth += 1
                elif t[j] == "]":
                    depth -= 1
                j += 1
            inner = t[i + 1:j - 1]
            depth2, semi = 0, -1
            for k, c in enumerate(inner):
                if c in "<([":
                    depth2 += 1
                elif c in ">)]":
                    depth2 -= 1
                elif c == ";" and depth2 == 0:
                    semi = k
                    break
            if semi >= 0:
                elem = self.norm_type(inner[:semi])
                n = inner[semi + 1:].strip()
                entry = self.consts.get(n)
                if entry is not None and isinstance(entry[1], int) and not isinstance(entry[1], bool):
                    n = str(entry[1])
                out.append(f"[{elem};{n}]")
            else:
                out.append(f"[{self.norm_type(inner)}]")
            i = j
        return "".join(out)

    def _eval_const(self, e, env=None, depth=0):
        """Evaluate a const expression (including calls to `const fn`).
        Raises KeyError(name) for an unknown const name."""
        if env is None:
            env = {}
        if depth > 64:
            raise CompileError("evaluation of a constant expression exceeded the recursion limit", span=getattr(e, "span", None))
        if isinstance(e, A.IntLit):
            return e.value
        if isinstance(e, A.FloatLit):
            return e.value
        if isinstance(e, A.BoolLit):
            return e.value
        if isinstance(e, A.CharLit):
            return e.value
        if isinstance(e, A.StrLit):
            return e.value
        if isinstance(e, A.Unary):
            v = self._eval_const(e.expr, env, depth)
            if e.op == "-":
                return -v
            if e.op == "!":
                if isinstance(v, bool):
                    return not v
                return ~v
            raise CompileError(f"unsupported operator `{e.op}` in a const expression", span=e.span)
        if isinstance(e, A.Cast):
            v = self._eval_const(e.expr, env, depth)
            if is_float(e.ty):
                return float(v)
            if is_int(e.ty):
                return int(v)
            return v
        if isinstance(e, A.Binary):
            op = e.op
            if op == "&&":
                return bool(self._eval_const(e.left, env, depth)) and bool(self._eval_const(e.right, env, depth))
            if op == "||":
                return bool(self._eval_const(e.left, env, depth)) or bool(self._eval_const(e.right, env, depth))
            a = self._eval_const(e.left, env, depth)
            b = self._eval_const(e.right, env, depth)
            try:
                if op == "+":
                    return a + b
                if op == "-":
                    return a - b
                if op == "*":
                    return a * b
                if op == "/":
                    if isinstance(a, int) and isinstance(b, int):
                        q = abs(a) // abs(b)
                        return -q if (a < 0) != (b < 0) else q
                    return a / b
                if op == "%":
                    if isinstance(a, int) and isinstance(b, int):
                        q = abs(a) // abs(b)
                        q = -q if (a < 0) != (b < 0) else q
                        return a - q * b
                    return a % b
            except ZeroDivisionError:
                raise CompileError("this const expression divides by zero", span=e.span)
            if op == "&":
                return a & b
            if op == "|":
                return a | b
            if op == "^":
                return a ^ b
            if op == "<<":
                return a << b
            if op == ">>":
                return a >> b
            if op == "==":
                return a == b
            if op == "!=":
                return a != b
            if op == "<":
                return a < b
            if op == "<=":
                return a <= b
            if op == ">":
                return a > b
            if op == ">=":
                return a >= b
            raise CompileError(f"unsupported operator `{op}` in a const expression", span=e.span)
        if isinstance(e, A.Ident):
            if e.name in env:
                return env[e.name]
            if e.name in self.consts:
                return self.consts[e.name][1]
            if e.name in ("true", "false"):
                return e.name == "true"
            raise KeyError(e.name)
        if isinstance(e, A.Assign):
            val = self._eval_const(e.value, env, depth)
            place = e.place
            if not isinstance(place, A.Ident) or place.name not in env:
                raise CompileError("unsupported assignment in const evaluation", span=e.span)
            if e.op is None:
                env[place.name] = val
            else:
                cur = env[place.name]
                op = e.op
                new_env = {"__l": cur, "__r": val}
                expr = A.Binary(op, A.Ident("__l", e.span), A.Ident("__r", e.span), e.span)
                env[place.name] = self._eval_const(expr, new_env, depth)
            return None
        if isinstance(e, A.Break):
            raise _ConstBreak()
        if isinstance(e, A.BlockExpr):
            return self._eval_const_block(e.block, env, depth)
        if isinstance(e, A.IfExpr):
            cond = self._eval_const(e.cond, env, depth)
            if cond:
                return self._eval_const_block(e.then, env, depth)
            if e.els is None:
                return None
            if isinstance(e.els, A.Block):
                return self._eval_const_block(e.els, env, depth)
            return self._eval_const(e.els, env, depth)
        if isinstance(e, A.Call) and isinstance(e.callee, A.Ident):
            name = e.callee.name
            fn = self.fns.get(name)
            if fn is None:
                # consts are evaluated before item collection; look up `const fn`
                # declarations directly in the program items.
                for it in self.program.items:
                    if isinstance(it, A.FnDecl) and it.name == name:
                        fn = it
                        break
            if fn is not None and getattr(fn, "is_const", False) and fn.body is not None:
                vals = [self._eval_const(a, env, depth + 1) for a in e.args]
                if len(vals) != len(fn.params):
                    raise CompileError(
                        f"this function takes {len(fn.params)} argument{'s' if len(fn.params) != 1 else ''} "
                        f"but {len(vals)} {'were' if len(vals) != 1 else 'was'} supplied", span=e.span)
                new_env = {p.name: v for p, v in zip(fn.params, vals)}
                try:
                    return self._eval_const_block(fn.body, new_env, depth + 1)
                except _ConstReturn as ret:
                    return ret.value
            if fn is not None:
                raise CompileError(
                    f"cannot call non-const fn `{name}` in constants", code="E0015", span=e.span,
                    labels=[Label(e.span, f"calls in constants are limited to constant functions", True)])
            raise KeyError(name)
        if isinstance(e, A.MethodCall):
            recv = self._eval_const(e.recv, env, depth)
            args = [self._eval_const(a, env, depth) for a in e.args]
            return self._eval_const_method(recv, e.name, args, e.span)
        raise CompileError(
            "this const expression is not supported in this compiler",
            span=getattr(e, "span", None))

    def _eval_const_method(self, recv, name, args, span):
        c = _ct.base(recv)
        if c in ("i32", "i64", "u8", "u16", "u32", "u64", "i8", "i16", "usize", "isize", "u128", "i128"):
            bits, signed = _ct.int_spec(c)
            if name == "wrapping_add":
                return _const_wrap(recv + args[0], bits, signed)
            if name == "wrapping_sub":
                return _const_wrap(recv - args[0], bits, signed)
            if name == "wrapping_mul":
                return _const_wrap(recv * args[0], bits, signed)
            if name == "abs":
                return abs(recv)
            if name == "pow":
                return _const_wrap(recv ** args[0], bits, signed)
            if name == "max":
                return max(recv, args[0])
            if name == "min":
                return min(recv, args[0])
        if c in ("str", "String"):
            if name == "len":
                return len(recv.encode("utf-8")) if isinstance(recv, str) else len(recv)
        if c == "char":
            if name == "is_ascii":
                return ord(recv) < 128
        raise CompileError(
            f"cannot call method `{name}` in a const expression in this compiler",
            code="E0015", span=span)

    def _eval_const_block(self, block, env, depth):
        for s in block.stmts:
            if isinstance(s, A.Let):
                val = self._eval_const(s.value, env, depth)
                if getattr(s, "pat", None) is not None:
                    raise CompileError("destructuring let is not supported in const evaluation", span=s.span)
                env[s.name] = val
            elif isinstance(s, A.ExprStmt):
                self._eval_const(s.expr, env, depth)
            elif isinstance(s, A.Return):
                val = None if s.expr is None else self._eval_const(s.expr, env, depth)
                raise _ConstReturn(val)
            elif isinstance(s, A.While):
                guard = 0
                while self._eval_const(s.cond, env, depth):
                    guard += 1
                    if guard > 100000:
                        raise CompileError("const evaluation exceeded the loop iteration limit", span=s.span)
                    try:
                        self._eval_const_block(s.body, env, depth)
                    except _ConstBreak:
                        break
            elif isinstance(s, A.Loop):
                guard = 0
                while True:
                    guard += 1
                    if guard > 100000:
                        raise CompileError("const evaluation exceeded the loop iteration limit", span=s.span)
                    try:
                        self._eval_const_block(s.body, env, depth)
                    except _ConstBreak:
                        break
            else:
                raise CompileError(
                    "this statement is not supported in const evaluation in this compiler",
                    span=getattr(s, "span", None))
        if block.tail is not None:
            return self._eval_const(block.tail, env, depth)
        return None

    def _const_type_ok(self, ty, value):
        if is_float(ty):
            return isinstance(value, (int, float)) and not isinstance(value, bool)
        if is_int(ty):
            return isinstance(value, int) and not isinstance(value, bool)
        if ty == "bool":
            return isinstance(value, bool)
        if ty == "char":
            return isinstance(value, str)
        return True

    def _collect_consts(self):
        self.consts = {}
        self.statics = {}
        pending = [it for it in self.program.items if isinstance(it, A.ConstDecl)]
        progress = True
        while pending and progress:
            progress = False
            rest = []
            for item in pending:
                try:
                    val = self._eval_const(item.expr)
                except KeyError:
                    rest.append(item)
                    continue
                except CompileError as e:
                    self.errors.append(e)
                    continue
                ty = self.norm_type(item.ty)
                if not self._const_type_ok(ty, val):
                    self.errors.append(CompileError(
                        "mismatched types", code="E0308", span=item.span,
                        labels=[Label(item.span, f"expected `{ty}`, found a different constant type", True)]))
                    continue
                if is_float(ty):
                    val = float(val)
                try:
                    if item.name in self.consts or item.name in self.statics:
                        self.dup_error(item.name, item.span)
                    g = self._check_global_name(item.name, item.span)
                    if not g:
                        continue
                except CompileError as e:
                    self.errors.append(e)
                    continue
                self.consts[item.name] = (ty, val)
                item.ty = ty
                item.evaluated = val
                progress = True
            pending = rest
        for item in pending:
            try:
                self._eval_const(item.expr)
            except KeyError as e:
                self.errors.append(CompileError(
                    f"cannot find value `{e.args[0]}` in this scope", code="E0425",
                    span=item.span, labels=[Label(item.span, "not found in this scope", True)]))
            except CompileError as e:
                self.errors.append(e)
        for item in self.program.items:
            if not isinstance(item, A.StaticDecl):
                continue
            try:
                if item.name in self.consts or item.name in self.statics:
                    self.dup_error(item.name, item.span)
                g = self._check_global_name(item.name, item.span)
                if not g:
                    continue
                ty = self.norm_type(item.ty)
                item.ty = ty
                self.statics[item.name] = (ty, item.mutable, item.expr, item.span)
            except CompileError as e:
                self.errors.append(e)

    def _check_global_name(self, name, span):
        if name in self.fns or name in self.structs or name in self.enums:
            self.errors.append(CompileError(
                f"the name `{name}` is defined multiple times", code="E0428", span=span,
                labels=[Label(span, f"`{name}` already exists in this scope", True)]))
            return False
        return True

    def _normalize_types(self):
        def norm_fn(fn):
            fn.ret = self.norm_type(fn.ret)
            for p in fn.params:
                p.ty = self.norm_type(p.ty)

        for item in self.program.items:
            if isinstance(item, A.FnDecl):
                norm_fn(item)
            elif isinstance(item, A.StructDecl):
                item.fields = [(f, self.norm_type(t)) for f, t in item.fields]
            elif isinstance(item, A.EnumDecl):
                item.variants = [
                    (v, ([self.norm_type(t) for t in fts] if fts is not None else None))
                    for v, fts in item.variants]
            elif isinstance(item, (A.ImplBlock, A.TraitDecl)):
                for m in item.methods:
                    norm_fn(m)
            elif isinstance(item, (A.ConstDecl, A.StaticDecl)):
                item.ty = self.norm_type(item.ty)

    def _check_statics(self):
        for name, (ty, mutable, expr, span) in self.statics.items():
            self.scopes = [{}]
            self.borrows = []
            self.fn_info = None
            self.fn_vars = {}
            self.borrow_target = None
            self.closure_outer = []
            self.cur_tbounds = {}
            self.cur_ret = None
            try:
                t = self.check_expr(expr, hint=ty)
                if not compat(ty, t):
                    self.type_mismatch(ty, base(t), expr.span)
            except CompileError as e:
                self.errors.append(e)

    # ------------------------------------------------------------- traits
    def _collect_traits_guarded(self):
        # traits are a pre-pass (bounds and impls may refer to them); guard each
        try:
            self._collect_traits()
        except CompileError as e:
            self.errors.append(e)

    def _validate_tparams(self, tparams):
        seen = set()
        for tp in tparams:
            if tp.name in seen:
                self.dup_error(tp.name, tp.span)
            seen.add(tp.name)
            for b in tp.bounds:
                if (b not in BUILTIN_BOUNDS and b not in self.EXTRA_BUILTIN_BOUNDS
                        and b not in self.traits and not is_fn_bound(b)):
                    known = ", ".join(f"`{x}`" for x in self.traits)
                    extra = f" or a trait declared here ({known})" if known else ""
                    raise CompileError(
                        f"cannot find trait `{b}` in this scope", code="E0405", span=tp.span,
                        labels=[Label(tp.span, "not found in this scope", True)],
                        note="this compiler knows the built-in bounds `Copy`, `Clone`, `PartialOrd`, `Ord`, `Eq`, `Display` and `Hash`"
                             + extra)

    def _self_kind(self, ty):
        if ty == "&Self":
            return "ref"
        if ty == "&mut Self":
            return "mut"
        if ty == "Self":
            return "value"
        return None

    def _collect_traits(self):
        """First pass: trait declarations (so later bounds/impls can refer to them)."""
        # `Drop` is built in: `trait Drop { fn drop(&mut self); }`
        if "Drop" not in self.traits:
            self.traits["Drop"] = {
                "drop": FnInfo("drop", [], "()", self_kind="mut", body=None, tparams=[]),
            }
        # `Iterator` is built in: `trait Iterator { type Item; fn next(&mut self) -> Option<Self::Item>; }`
        self.traits.setdefault("Iterator", {
            "next": FnInfo("next", [], "Option<Self::Item>", self_kind="mut", body=None, tparams=[])
        })
        self.trait_assoc.setdefault("Iterator", ["Item"])
        # `IntoIterator` is built in: `trait IntoIterator { type Item; type IntoIter; fn into_iter(self) -> Self::IntoIter; }`
        self.traits.setdefault("IntoIterator", {
            "into_iter": FnInfo("into_iter", [], "Self::IntoIter", self_kind="value", body=None, tparams=[])
        })
        self.trait_assoc.setdefault("IntoIterator", ["Item", "IntoIter"])
        for item in self.program.items:
            if not isinstance(item, A.TraitDecl):
                continue
            if item.name in self.traits or item.name in BUILTIN_BOUNDS or item.name in self.EXTRA_BUILTIN_BOUNDS:
                self.dup_error(item.name, item.span)
            sig = {}
            for m in item.methods:
                if m.name in sig:
                    self.dup_error(m.name, m.span)
                has_self = bool(m.params) and m.params[0].name == "self"
                if not has_self:
                    raise CompileError(
                        "trait methods without `self` are not supported in this compiler",
                        span=m.span,
                        labels=[Label(m.span, "trait methods here must take `self`, `&self` or `&mut self`", True)])
                kind = self._self_kind(m.params[0].ty)
                info = FnInfo(m.name, list(m.params[1:]), m.ret,
                              self_kind=kind, body=m.body, tparams=[],
                              target="Self", self_type="Self", span=m.span)
                sig[m.name] = info
                if m.body is not None:
                    info.trait_default_of = item.name
                    self.trait_default_infos.append(info)
            self.traits[item.name] = sig
            self.trait_assoc[item.name] = list(getattr(item, "assoc", []) or [])
            self.trait_supertraits[item.name] = list(getattr(item, "supertraits", []) or [])
        for tname, sups in self.trait_supertraits.items():
            for sup in sups:
                if sup not in self.traits and sup not in BUILTIN_BOUNDS and sup not in self.EXTRA_BUILTIN_BOUNDS:
                    raise CompileError(
                        f"cannot find trait `{sup}` in this scope", code="E0405",
                        span=next((it.span for it in self.program.items
                                   if isinstance(it, A.TraitDecl) and it.name == tname), None),
                        labels=[])
        # Supertrait obligations for concrete impls are checked after all impls
        # are registered (declaration order should not matter).
        self._pending_supertrait_checks = True

    def _collect_use(self, item):
        path = tuple(item.path)
        if len(path) >= 2 and path[-1] == "self":
            path = path[:-1]
        # Local enum glob import: `use MyEnum::*;`
        if len(path) == 2 and path[1] == "*":
            enum_name = path[0]
            enum_decl = next(
                (it for it in self.program.items
                 if isinstance(it, A.EnumDecl) and it.name == enum_name),
                None,
            )
            if enum_decl is not None:
                for var in enum_decl.variants:
                    vname = var[0] if isinstance(var, tuple) else var.name
                    self.uses[vname] = (enum_name, vname)
                return
        if path not in self.MINI_STD:
            raise CompileError(
                f"unresolved import `{'::'.join(path)}`", code="E0432", span=item.span,
                labels=[Label(item.span, "no such item in this compiler's mini-std", True)],
                note="the mini-std knows `std::cmp::{max,min,Reverse}`, `std::vec::Vec`, "
                     "`std::collections::{HashMap,BTreeMap,HashSet}`, `std::fs::File`, "
                     "`std::fmt::Display`, `std::hash::Hash`, "
                     "`std::io::{self,Read,Write,BufRead,BufReader,stdin,stdout,stderr,Error}`, "
                     "`std::process::{self,exit}` and `std::env::{self,args}`")
        if path == ("std", "vec", "Vec"):
            local = item.alias or "Vec"
        else:
            local = item.alias or path[-1]
        self.uses[local] = path
        self.use_decls.append((local, path, item.span, list(getattr(item, "allows", []) or [])))

    def collect(self):
        for item in self.program.items:
            if isinstance(item, A.TraitDecl):
                continue
            try:
                self._collect_one(item)
            except CompileError as e:
                self.errors.append(e)
        for item in self.program.items:
            if isinstance(item, (A.StructDecl, A.EnumDecl)):
                try:
                    self._validate_derives(item)
                except CompileError as e:
                    self.errors.append(e)
        if getattr(self, "_pending_supertrait_checks", False):
            self._pending_supertrait_checks = False
            for tname, sups in self.trait_supertraits.items():
                for target in list(self.trait_impls.get(tname, {}).keys()):
                    for sup in sups:
                        if not self.satisfies_bound(target, sup):
                            self.errors.append(CompileError(
                                f"the trait bound `{target}: {sup}` is not satisfied",
                                code="E0277",
                                labels=[Label(self.trait_impl_spans.get((tname, target)), f"required by the supertrait `{tname}: {sup}`", True)],
                                note=f"`{tname}` requires `{target}` to implement `{sup}`"))

    def _collect_one(self, item):
        if isinstance(item, A.ExternCrate):
            if item.name in ("std", "core", "alloc"):
                return
            raise CompileError(
                f"can't find crate for `{item.name}`",
                code="E0463", span=item.span,
                labels=[Label(item.span, "external crates are not available in this compiler", True)],
                note="only the built-in mini-std (`std`, `core`, `alloc`) is available")
        if isinstance(item, A.UseDecl):
            self._collect_use(item)
            return
        if isinstance(item, A.FnDecl):
            if item.name in self.fns or item.name in ("Some", "Ok", "Err"):
                self.dup_error(item.name, item.span)
            self._validate_tparams(item.tparams)
            self.fns[item.name] = FnInfo(
                item.name, [p for p in item.params], item.ret, body=item.body,
                tparams=list(item.tparams), span=item.span,
                allows=list(getattr(item, "allows", []) or []),
                is_const=bool(getattr(item, "is_const", False)),
                module=getattr(item, "_rp_module", ()) or ())
        elif isinstance(item, A.StructDecl):
            self._validate_tparams(item.tparams)
            self.structs[item.name] = list(item.fields)
            self.tuple_structs[item.name] = bool(getattr(item, "tuple", False))
            self.struct_tparams[item.name] = list(item.tparams)
            self.struct_derives[item.name] = set(getattr(item, "derives", []) or [])
            self.struct_field_vis[item.name] = dict(getattr(item, "field_vis", {}) or {})
            self.struct_module[item.name] = getattr(item, "_rp_module", ()) or ()
            self.struct_display[item.name] = getattr(item, "_rp_orig_name", item.name)
        elif isinstance(item, A.EnumDecl):
            if item.name in self.enums:
                self.dup_error(item.name, item.span)
            self._validate_tparams(item.tparams)
            self.enums[item.name] = {v: f for v, f in item.variants}
            self.enum_tparams[item.name] = list(item.tparams)
            self.enum_derives[item.name] = set(getattr(item, "derives", []) or [])
        elif isinstance(item, A.ImplBlock):
            if item.trait_name is not None:
                self._collect_trait_impl(item)
                return
            if item.target not in self.structs and item.target not in self.enums:
                raise CompileError(
                    f"cannot find type `{item.target}` in this scope",
                    code="E0412", span=item.span)
            self._validate_tparams(item.tparams)
            decl_tps = (self.struct_tparams.get(item.target)
                        or self.enum_tparams.get(item.target) or [])
            if decl_tps:
                names = [tp.name for tp in decl_tps]
                own = [tp.name for tp in item.tparams]
                targs = [base(a) for a in item.args]
                if own != names or targs != names:
                    raise CompileError(
                        f"impl of generic type `{item.target}` must be written "
                        f"`impl<{', '.join(names)}> {item.target}<{', '.join(names)}>`",
                        span=item.span,
                        labels=[Label(item.span, "unsupported generic impl form in this compiler", True)])
                decl_bounds = {tp.name: list(tp.bounds) for tp in decl_tps}
                impl_tps = [A.TypeParam(tp.name, tp.bounds or decl_bounds.get(tp.name, []),
                                        tp.span) for tp in item.tparams]
                self_type = f"{item.target}<{','.join(names)}>"
            else:
                if item.tparams or item.args:
                    raise CompileError(
                        f"type `{item.target}` takes no type parameters",
                        span=item.span,
                        labels=[Label(item.span, "this type is not generic", True)])
                impl_tps = []
                self_type = item.target
            for m in item.methods:
                if m.tparams:
                    raise CompileError(
                        "generic methods are not supported in this compiler; put the type parameters on the `impl`",
                        span=m.tparams[0].span)
                has_self = bool(m.params) and m.params[0].name == "self"
                if has_self:
                    st = m.params[0].ty
                    kind = "ref" if st == "&Self" else ("mut" if st == "&mut Self" else "value")
                    info = FnInfo(m.name, list(m.params[1:]), m.ret,
                                  self_kind=kind, target=item.target, body=m.body,
                                  tparams=impl_tps, self_type=self_type, span=m.span,
                                  allows=list(getattr(m, "allows", []) or []),
                                  module=getattr(m, "_rp_module", ()) or (),
                                  visibility=getattr(m, "visibility", "private"))
                else:
                    info = FnInfo(m.name, list(m.params), m.ret,
                                  target=item.target, body=m.body,
                                  tparams=impl_tps, self_type=self_type, span=m.span,
                                  allows=list(getattr(m, "allows", []) or []),
                                  module=getattr(m, "_rp_module", ()) or (),
                                  visibility=getattr(m, "visibility", "private"))
                key = (item.target, m.name)
                table = self.methods if has_self else self.assoc
                if key in table or key in (self.methods if not has_self else self.assoc):
                    self.dup_error(m.name, m.span)
                table[key] = info

    def _collect_from_impl(self, item):
        """Register `impl From<Src> for Dst { fn from(v: Src) -> Dst { ... } }`."""
        target = item.target
        if target not in self.structs and target not in self.enums and target not in (
                "String", "i64", "i32", "u64", "u32", "i16", "u16", "i8", "u8",
                "usize", "isize", "i128", "u128", "f64", "f32", "bool", "char"):
            raise CompileError(
                f"cannot find type `{target}` in this scope", code="E0412", span=item.span)
        targs = list(getattr(item, "trait_args", []) or [])
        if len(targs) != 1:
            raise CompileError(
                "the type parameter `T` of trait `From` is not specified",
                code="E0393", span=item.span,
                labels=[Label(item.span, "expected exactly one type argument: `From<Src>`", True)])
        src = self.norm_type(targs[0])
        dst = self.norm_type(target)
        if item.methods and any(m.name != "from" for m in item.methods):
            bad = next(m for m in item.methods if m.name != "from")
            raise CompileError(
                f"method `{bad.name}` is not a member of trait `From`",
                code="E0407", span=bad.span,
                labels=[Label(bad.span, "not a member of trait `From`", True)])
        if not item.methods:
            raise CompileError(
                "not all trait items implemented, missing: `from`",
                code="E0046", span=item.span,
                labels=[Label(item.span, "missing `from` in implementation of `From`", True)])
        m = item.methods[0]
        if len(m.params) != 1 or (m.params and m.params[0].name == "self"):
            raise CompileError(
                "method `from` has an incompatible type for trait `From`",
                code="E0053", span=m.span,
                labels=[Label(m.span, "expected a single value parameter, no receiver", True)])
        pty = self.norm_type(m.params[0].ty)
        if not (compat(src, pty) and compat(pty, src)):
            raise CompileError(
                "method `from` has an incompatible type for trait `From`",
                code="E0053", span=m.params[0].span,
                labels=[Label(m.params[0].span, f"expected `{src}`, found `{pty}`", True)])
        ret = self.norm_type(m.ret)
        if not (compat(dst, ret) and compat(ret, dst)):
            raise CompileError(
                "mismatched types", code="E0308", span=m.span,
                labels=[Label(m.span, f"expected `{dst}`, found `{ret}`", True)])
        key = (base(src), base(dst))
        if key in self.from_impls:
            raise CompileError(
                f"conflicting implementations of trait `From<{src}>` for type `{dst}`",
                code="E0119", span=item.span,
                labels=[Label(item.span, "conflicting implementation in this scope", True)])
        info = FnInfo("from", [m.params[0]], dst, self_kind=None,
                      target=base(dst), body=m.body, tparams=list(item.tparams or []),
                      self_type=dst, trait_name="From", span=m.span,
                      allows=list(getattr(m, "allows", []) or []),
                      module=getattr(m, "_rp_module", ()) or ())
        self.from_impls[key] = info
        m.ret = dst
        m.params[0].ty = src

    def _collect_trait_impl(self, item):
        trait = item.trait_name
        if trait == "From":
            self._collect_from_impl(item)
            return
        if trait not in self.traits:
            raise CompileError(
                f"cannot find trait `{trait}` in this scope", code="E0405", span=item.span,
                labels=[Label(item.span, "not found in this scope", True)],
                note="declare it first with `trait " + trait + " { ... }`")
        target = item.target
        if target not in self.structs and target not in self.enums:
            raise CompileError(
                f"cannot find type `{target}` in this scope", code="E0412", span=item.span)
        decl_tps = (self.struct_tparams.get(target)
                    or self.enum_tparams.get(target) or [])
        impl_tps = list(item.tparams or [])
        if impl_tps:
            self._validate_tparams(impl_tps)
        if decl_tps or impl_tps:
            decl_bounds = {tp.name: list(tp.bounds) for tp in decl_tps}
            impl_tps = [
                A.TypeParam(tp.name, tp.bounds or decl_bounds.get(tp.name, []), tp.span)
                for tp in impl_tps
            ]
            if item.args:
                self_type = f"{target}<{','.join(base(a) for a in item.args)}>"
            elif decl_tps:
                self_type = f"{target}<{','.join(tp.name for tp in decl_tps)}>"
            else:
                self_type = target
        else:
            self_type = target
        if not hasattr(self, "trait_impl_spans"):
            self.trait_impl_spans = {}
        self.trait_impl_spans[(trait, target)] = item.span
        by_type = self.trait_impls.setdefault(trait, {})
        if target in by_type:
            raise CompileError(
                f"conflicting implementations of trait `{trait}` for type `{target}`",
                code="E0119", span=item.span,
                labels=[Label(item.span, "conflicting implementation in this scope", True)])
        sig = self.traits[trait]
        subst = {"Self": self_type}
        expected_assoc = list(self.trait_assoc.get(trait, []))
        raw_assoc = getattr(item, "assoc", {}) or {}
        for aname in raw_assoc:
            if aname not in expected_assoc:
                raise CompileError(
                    f"type `{aname}` is not a member of trait `{trait}`",
                    code="E0437", span=item.span,
                    labels=[Label(item.span, f"not a member of trait `{trait}`", True)])
        resolved_assoc = {
            aname: (self.norm_type(aty) if hasattr(self, "norm_type") else aty)
            for aname, aty in raw_assoc.items()
        }
        # Backwards compatibility for `impl Iterator for T { fn next(&mut self) -> Option<E> }`
        # written without an explicit `type Item = E;`.
        if trait == "Iterator" and "Item" not in resolved_assoc:
            for m in item.methods:
                if m.name == "next":
                    _next_inner = _ir.unwrap_generic(m.ret, "Option")
                    if _next_inner is not None:
                        resolved_assoc["Item"] = _next_inner
                        break
        missing_assoc = [a for a in expected_assoc if a not in resolved_assoc]
        if missing_assoc:
            names = ", ".join(f"`{x}`" for x in missing_assoc)
            raise CompileError(
                f"not all trait items implemented, missing: {names}",
                code="E0046", span=item.span,
                labels=[Label(item.span, f"missing {names} in implementation of `{trait}` for `{target}`", True)])
        for m in item.methods:
            for p in m.params:
                p.ty = subst_assoc(p.ty, resolved_assoc)
            m.ret = subst_assoc(m.ret, resolved_assoc)
        methods = {}
        for m in item.methods:
            if m.name not in sig:
                raise CompileError(
                    f"method `{m.name}` is not a member of trait `{trait}`",
                    code="E0407", span=m.span,
                    labels=[Label(m.span, f"not a member of trait `{trait}`", True)])
            if m.name in methods:
                self.dup_error(m.name, m.span)
            if m.tparams:
                raise CompileError(
                    "generic methods are not supported in this compiler", span=m.tparams[0].span)
            tm = sig[m.name]
            has_self = bool(m.params) and m.params[0].name == "self"
            kind = self._self_kind(m.params[0].ty) if has_self else None
            if kind != tm.self_kind:
                want = {"ref": "&self", "mut": "&mut self", "value": "self"}[tm.self_kind]
                raise CompileError(
                    f"method `{m.name}` has an incompatible type for trait `{trait}`",
                    code="E0053", span=m.span,
                    labels=[Label(m.span, f"expected receiver `{want}`, found `"
                                          + (m.params[0].ty if has_self else "no receiver") + "`", True)])
            rest = list(m.params[1:]) if has_self else list(m.params)
            if len(rest) != len(tm.params):
                raise CompileError(
                    f"method `{m.name}` has an incompatible type for trait `{trait}`",
                    code="E0053", span=m.span,
                    labels=[Label(m.span,
                                  f"expected {len(tm.params)} argument{'s' if len(tm.params) != 1 else ''}, "
                                  f"found {len(rest)}", True)])
            for ip, tp in zip(rest, tm.params):
                exp = subst_assoc(subst_type(tp.ty, subst), resolved_assoc)
                if exp != ip.ty:
                    raise CompileError(
                        f"method `{m.name}` has an incompatible type for trait `{trait}`",
                        code="E0053", span=ip.span,
                        labels=[Label(ip.span, f"expected `{exp}`, found `{ip.ty}`", True)])
            exp_ret = subst_assoc(subst_type(tm.ret, subst), resolved_assoc)
            if exp_ret != m.ret and not (compat(exp_ret, m.ret) and compat(m.ret, exp_ret)):
                raise CompileError(
                    "mismatched types", code="E0308", span=m.span,
                    labels=[Label(m.span, f"expected `{exp_ret}`, found `{m.ret}`", True)],
                    note=f"return type of `{m.name}` in `impl {trait} for {target}`")
            methods[m.name] = FnInfo(m.name, rest, m.ret, self_kind=tm.self_kind,
                                     target=target, body=m.body, tparams=impl_tps,
                                     self_type=self_type, trait_name=trait, span=m.span,
                                     allows=list(getattr(m, "allows", []) or []),
                                     module=getattr(m, "_rp_module", ()) or ())
        missing = [name for name in sig
                   if name not in methods and getattr(sig[name], "body", None) is None]
        if missing:
            names = ", ".join(f"`{x}`" for x in missing)
            raise CompileError(
                f"not all trait items implemented, missing: {names}",
                code="E0046", span=item.span,
                labels=[Label(item.span, f"missing {names} in implementation of `{trait}` for `{target}`", True)])
        for name, tm in sig.items():
            if name not in methods and getattr(tm, "body", None) is not None:
                methods[name] = tm
        by_type[target] = methods
        if resolved_assoc:
            self.trait_impl_assoc[(trait, target)] = dict(resolved_assoc)
        if trait == "Iterator":
            self.iter_items[target] = resolved_assoc["Item"]

    def dup_error(self, name, span):
        raise CompileError(
            f"the name `{name}` is defined multiple times",
            code="E0428", span=span,
            labels=[Label(span, f"`{name}` redefined here", True)])

    def type_is_copy(self, t):
        """`is_copy`, aware of `T: Copy` bounds and user types that derive `Copy`."""
        return self._is_copy_deep(t, set())

    def _is_copy_deep(self, t, seen):
        if t in self.cur_tbounds:
            return "Copy" in self.cur_tbounds[t]
        if _ir.is_ref(t):
            return True
        if t in COPY_PRIMS or is_fn_type(t):
            return True
        if is_tuple(t):
            return all(self._is_copy_deep(x, seen) for x in tuple_elems(t))
        ap = array_parts(t)
        if ap is not None:
            return self._is_copy_deep(ap[0], seen)
        opt_inner = _ir.unwrap_generic(t, "Option")
        if opt_inner is not None:
            return self._is_copy_deep(opt_inner, seen)
        res_args = _ir.unwrap_generic_args(t, "Result")
        if res_args is not None:
            return all(self._is_copy_deep(x, seen) for x in res_args)
        head, args = type_head(t)
        if head in self.structs:
            if "Copy" not in self.struct_derives.get(head, set()):
                return False
            if head in seen:
                return False
            seen = seen | {head}
            decl_tps = self.struct_tparams.get(head) or []
            sargs = args if args is not None else ["?" for _ in decl_tps]
            subst = {tp.name: a for tp, a in zip(decl_tps, sargs)} if len(sargs) == len(decl_tps) else {}
            return all(self._is_copy_deep(subst_type(fty, subst), seen)
                       for _fn, fty in self.structs[head])
        if head in self.enums:
            if "Copy" not in self.enum_derives.get(head, set()):
                return False
            if head in seen:
                return False
            seen = seen | {head}
            decl_tps = self.enum_tparams.get(head) or []
            sargs = args if args is not None else ["?" for _ in decl_tps]
            subst = {tp.name: a for tp, a in zip(decl_tps, sargs)} if len(sargs) == len(decl_tps) else {}
            for _vn, fts in self.enums[head].items():
                if fts and not all(self._is_copy_deep(subst_type(fty, subst), seen) for fty in fts):
                    return False
            return True
        return False

    def _validate_derives(self, item):
        derives = set(getattr(item, "derives", []) or [])
        if "Copy" not in derives:
            return
        old = self.cur_tbounds
        self.cur_tbounds = {tp.name: list(tp.bounds) for tp in item.tparams}
        try:
            if isinstance(item, A.StructDecl):
                for fname, fty in item.fields:
                    if not self.type_is_copy(fty):
                        raise CompileError(
                            "the trait `Copy` cannot be implemented for this type",
                            code="E0204", span=item.span,
                            labels=[Label(item.span, f"field `{fname}` does not implement `Copy`", True)],
                            note=f"field `{fname}` has type `{fty}`, which does not implement `Copy`",
                            help=f"add `#[derive(Copy)]` to `{fty}` or remove `Copy` from `{item.name}`")
            else:
                for vname, fts in item.variants:
                    for fty in fts or []:
                        if not self.type_is_copy(fty):
                            raise CompileError(
                                "the trait `Copy` cannot be implemented for this type",
                                code="E0204", span=item.span,
                                labels=[Label(item.span, f"field `{vname}` does not implement `Copy`", True)],
                                note=f"variant `{vname}` has a field of type `{fty}`, which does not implement `Copy`")
        finally:
            self.cur_tbounds = old

    def _trait_implies(self, sub, sup):
        """True if implementing `sub` requires implementing `sup`."""
        seen = set()
        stack = [sub]
        while stack:
            t = stack.pop()
            if t in seen:
                continue
            seen.add(t)
            for b in self.trait_supertraits.get(t, []):
                if b == sup:
                    return True
                stack.append(b)
        return False

    def satisfies_bound(self, ty, bound):
        ty = base(ty)
        if ty == "?" or unknown(ty):
            return True
        if ty in self.cur_tbounds:
            bs = self.cur_tbounds[ty]
            if bound in bs:
                return True
            if any(self._trait_implies(b, bound) for b in bs if b in self.traits):
                return True
            if bound == "PartialOrd" and "Ord" in bs:
                return True
            if bound == "Eq" and "Ord" in bs:
                return True
            return False
        if bound in self.traits:
            return base(ty) in self.trait_impls.get(bound, {})
        if bound == "Copy":
            return self.type_is_copy(ty)
        if bound == "Clone":
            return True
        if bound == "PartialOrd":
            return is_numeric(ty) or ty in ("char", "str", "String")
        if bound in ("Ord", "Eq"):
            return is_int(ty) or ty in ("char", "str", "String")
        if bound == "PartialEq":
            return is_numeric(ty) or ty in ("char", "str", "String", "bool")
        if bound in ("Display", "Hash"):
            fn = getattr(_ct, "satisfies_builtin_trait", None)
            if fn is not None:
                return fn(bound, ty)
            prims = ("i64", "u64", "i32", "u32", "i16", "u16", "i8", "u8",
                     "i128", "u128", "usize", "isize", "char", "str", "String", "bool")
            if bound == "Display":
                prims = prims + ("f64", "f32")
            if ty in prims:
                return True
            if is_tuple(ty):
                return all(self.satisfies_bound(el, bound) for el in tuple_elems(ty))
            return False
        if is_fn_bound(bound):
            bf = fn_type_parts(fn_bound_type(bound))
            af = fn_type_parts(ty) if ty.startswith("fn(") else None
            if bf is None or af is None:
                return False
            ba, br = bf
            aa, ar = af
            return (len(ba) == len(aa)
                    and all(compat(x, y) for x, y in zip(ba, aa))
                    and compat(br, ar))
        return False

    def check_tp_bounds(self, tparams, tmap, span):
        """Enforce `T: Bound` for each type parameter bound by `tmap`."""
        for tp in tparams:
            if tp.name not in tmap:
                continue
            ty = tmap[tp.name]
            for b in tp.bounds:
                b = self._subst_bound(b, tmap)
                if not self.satisfies_bound(ty, b):
                    raise CompileError(
                        f"the trait bound `{base(ty)}: {b}` is not satisfied",
                        code="E0277", span=span,
                        labels=[Label(span, f"`{base(ty)}` does not implement `{b}` in this compiler", True)],
                        note=f"required by type parameter `{tp.name}: {b}`")

    def _subst_bound(self, b, tmap):
        if is_fn_bound(b):
            parts = fn_type_parts(fn_bound_type(b))
            if parts is not None:
                args, ret = parts
                args = [subst_type(x, tmap) for x in args]
                ret = subst_type(ret, tmap)
                head = b[:b.index("(")]
                return head + "(" + ",".join(args) + ")->" + ret
        return b

    def check_type_bounds(self, name, args, span):
        tps = self.struct_tparams.get(name) or self.enum_tparams.get(name) or []
        if not tps or not args or len(tps) != len(args):
            return
        for tp, a in zip(tps, args):
            for b in tp.bounds:
                if not self.satisfies_bound(a, b):
                    raise CompileError(
                        f"the trait bound `{base(a)}: {b}` is not satisfied",
                        code="E0277", span=span,
                        labels=[Label(span, f"`{base(a)}` does not implement `{b}` in this compiler", True)],
                        note=f"required by type parameter `{tp.name}: {b}` of `{name}`")

    def unify(self, pat, act, tmap, tnames, span):
        """Match a (possibly type-variable-containing) pattern type against an
        actual type, binding type variables in `tmap`."""
        pat = subst_type(pat, tmap)
        if pat in tnames:
            if pat in tmap:
                if not (compat(tmap[pat], act) or compat(act, tmap[pat])):
                    self.type_mismatch(tmap[pat], base(act), span)
                return
            tmap[pat] = act
            return
        if _ir.is_ref(pat):
            self.unify(base(pat), base(act), tmap, tnames, span)
            return
        ps = slice_elem(pat)
        if ps is not None:
            aa = base(act)
            as_ = slice_elem(aa)
            if as_ is not None:
                self.unify(ps, as_, tmap, tnames, span)
                return
            ap = array_parts(aa)
            if ap is not None:
                self.unify(ps, ap[0], tmap, tnames, span)
                return
            vec_elem = _ir.unwrap_generic(aa, "Vec")
            if vec_elem is not None:
                self.unify(ps, vec_elem, tmap, tnames, span)
                return
            self.type_mismatch(base(pat), aa, span)
            return
        if is_tuple(pat) or is_tuple(act):
            pe, ae = tuple_elems(pat) if is_tuple(pat) else None, tuple_elems(act) if is_tuple(act) else None
            if pe is None or ae is None or len(pe) != len(ae):
                if act == "?":
                    return
                self.type_mismatch(base(pat), base(act), span)
            for p, a in zip(pe, ae):
                self.unify(p, a, tmap, tnames, span)
            return
        ph, pargs = type_head(pat)
        ah, aargs = type_head(act)
        if pargs is not None:
            if ah != ph or aargs is None or len(pargs) != len(aargs):
                if compat(pat, act):
                    return
                self.type_mismatch(pat, base(act), span)
            for p, a in zip(pargs, aargs):
                self.unify(p, a, tmap, tnames, span)
            return
        if not compat(pat, act):
            self.type_mismatch(base(pat), base(act), span)

    def _check_generic_call(self, fn, args, e, selfmap=None, hint=None):
        selfmap = selfmap or {}
        tnames = [tp.name for tp in fn.tparams]
        tmap = {}
        if len(args) != len(fn.params):
            self._arity(len(fn.params), args, e, f"function `{fn.name}`")
        ret_raw = subst_type(fn.ret, selfmap)
        # Use the expected return type to bind type parameters before checking
        # arguments, so argument expressions receive concrete hints.
        if hint is not None and any(n not in tmap for n in tnames):
            hh, hargs = type_head(base(hint))
            rh, rargs = type_head(ret_raw)
            if hh == rh and hargs is not None and rargs is not None and len(hargs) == len(rargs):
                self.unify(ret_raw, base(hint), tmap, tnames, e.span)
        for p, a in zip(fn.params, args):
            pat = subst_type(p.ty, selfmap)
            if mentions_typevar(pat, tnames) and all(n in tmap for n in tnames):
                hint_p = subst_type(pat, tmap)
            else:
                hint_p = pat if not mentions_typevar(pat, tnames) else None
            if hint_p is None and pat in tnames:
                for tp in fn.tparams:
                    if tp.name == pat:
                        for b in tp.bounds:
                            if b.startswith("Fn") and "(" in b:
                                hint_p = "fn" + b[b.index("("):]
                                break
                        break
            t = self.check_expr(a, hint=hint_p)
            self.unify(pat, t, tmap, tnames, a.span)
            if not _ir.is_ref(p.ty):
                self.move_if_needed(a)
        self.check_tp_bounds(fn.tparams, tmap, e.span)
        missing = [n for n in tnames if n not in tmap]
        if missing:
            names = ", ".join(f"`{m}`" for m in missing)
            raise CompileError(
                "type annotations needed", code="E0282", span=e.span,
                labels=[Label(e.span, f"cannot infer type parameter {names}", True)],
                help="this compiler has no turbofish; pass an argument or annotate the binding to pin the type")
        return subst_type(ret_raw, tmap)
