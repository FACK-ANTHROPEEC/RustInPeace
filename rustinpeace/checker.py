"""Type checker + (toy) borrow checker for rustinpeace.

This is the part that makes RustInPeace more than a pretty interpreter: it
tracks ownership (move semantics) and borrows (shared / mutable), and reports
rustc-flavoured errors like `error[E0382]: use of moved value`.

Borrow checking is *NLL-lite*: a borrow created by `let r = &x;` is carried by
the reference variable `r` and dies after the last statement of the block that
mentions `r` (a forward last-use approximation, not rustc's full dataflow).
Borrows not bound to a variable (e.g. `f(&v)` arguments) are temporaries and
are released at the end of the call. Any borrow still alive is released at the
end of the block that created it.
"""
from dataclasses import dataclass
import builtins
import keyword
from typing import Optional

from . import ast_nodes as A
from .diagnostics import CompileError, Label


# ------------------------------------------------------------- type helpers

COPY_PRIMS = ("i64", "f64", "bool", "char", "str", "()")


def _py_ident(name):
    if name in keyword.kwlist or hasattr(builtins, name):
        return name + "_"
    return name


def trait_attr(trait_name, method_name):
    """Python attribute used for a trait method (deterministic, collision-free,
    and reserved under `_rp_` so user fields can never shadow it)."""
    t = _py_ident(trait_name)
    m = _py_ident(method_name)
    return f"_rp_t{len(t)}_{t}_{m}"


def base(t):
    """Remove the outer reference, if any."""
    if t.startswith("&mut "):
        return t[5:]
    if t.startswith("&"):
        return t[1:]
    return t


def split_args(s):
    out, depth, cur = [], 0, []
    for ch in s:
        if ch in "<(":
            depth += 1
        elif ch in ">)":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur:
        out.append("".join(cur).strip())
    return out


def is_tuple(t):
    return t.startswith("(") and t.endswith(")") and t != "()"


def tuple_elems(t):
    return split_args(t[1:-1]) if is_tuple(t) else []


def is_copy(t):
    if t.startswith("&"):
        return True
    if t in COPY_PRIMS:
        return True
    if is_fn_type(t):
        return True
    if is_tuple(t):
        return all(is_copy(x) for x in tuple_elems(t))
    if t.startswith("Option<") and t.endswith(">"):
        return is_copy(t[7:-1])
    if t.startswith("Result<") and t.endswith(">"):
        return all(is_copy(x) for x in split_args(t[7:-1]))
    return False


def is_fn_type(t):
    return t.startswith("fn(")


def fn_type_parts(t):
    """Split `fn(A,B)->R` into ([A, B], R); None if `t` is not a fn type."""
    if not t.startswith("fn("):
        return None
    depth = 0
    for j in range(2, len(t)):
        if t[j] == "(":
            depth += 1
        elif t[j] == ")":
            depth -= 1
            if depth == 0:
                inner = t[3:j]
                rest = t[j + 1:]
                ret = rest[2:] if rest.startswith("->") else "()"
                return (split_args(inner) if inner else []), ret
    return None


def type_head(t):
    """`Pair<i64>` -> ('Pair', ['i64']); `i64` -> ('i64', None)."""
    if is_fn_type(t):
        return t, None
    i = t.find("<")
    if i > 0 and t.endswith(">"):
        return t[:i], split_args(t[i + 1:-1])
    return t, None


def subst_type(t, mapping):
    """Substitute type variables (and `Self`) in a type string."""
    if not mapping:
        return t
    if t in mapping:
        return mapping[t]
    if t.startswith("&mut "):
        return "&mut " + subst_type(t[5:], mapping)
    if t.startswith("&"):
        return "&" + subst_type(t[1:], mapping)
    if is_tuple(t):
        return "(" + ",".join(subst_type(x, mapping) for x in tuple_elems(t)) + ")"
    if is_fn_type(t):
        ptys, rt = fn_type_parts(t)
        return ("fn(" + ",".join(subst_type(x, mapping) for x in ptys)
                + ")->" + subst_type(rt, mapping))
    head, args = type_head(t)
    if args is not None:
        return head + "<" + ",".join(subst_type(a, mapping) for a in args) + ">"
    return t


def mentions_typevar(t, names):
    """True if identifier `t` mentions any of the type-parameter names."""
    cur = []
    for ch in t + "\0":
        if ch.isalnum() or ch == "_":
            cur.append(ch)
        else:
            if cur and "".join(cur) in names:
                return True
            cur = []
    return False


BUILTIN_BOUNDS = ("Copy", "Clone", "PartialOrd", "Ord", "Eq")


def compat(expected, actual):
    """Loose compatibility: references are auto-dereffed, str/String mix."""
    e, a = base(expected), base(actual)
    if e == "?" or a == "?" or a == "!":
        return True
    if e == a:
        return True
    if e in ("str", "String") and a in ("str", "String"):
        return True
    if is_tuple(e) and is_tuple(a):
        ee, aa = tuple_elems(e), tuple_elems(a)
        return len(ee) == len(aa) and all(compat(x, y) for x, y in zip(ee, aa))
    for ctor in ("Vec", "Option"):
        p = ctor + "<"
        if e.startswith(p) and a.startswith(p) and e.endswith(">") and a.endswith(">"):
            return compat(e[len(p):-1], a[len(p):-1])
    p = "Result<"
    if e.startswith(p) and a.startswith(p) and e.endswith(">") and a.endswith(">"):
        ee, aa = split_args(e[len(p):-1]), split_args(a[len(p):-1])
        if len(ee) == 2 and len(aa) == 2:
            return compat(ee[0], aa[0]) and compat(ee[1], aa[1])
    he, ha = type_head(e), type_head(a)
    if he[1] is not None and ha[1] is not None and he[0] == ha[0] and len(he[1]) == len(ha[1]):
        return all(compat(x, y) for x, y in zip(he[1], ha[1]))
    return False


def unknown(t):
    return "?" in t


def norm_unknown(t, hint):
    if unknown(t) and hint and not unknown(hint) and compat(hint, t):
        return hint
    return t


def parse_format(fmt):
    """Parse a Rust format string into parts.

    Returns a list of ('lit', raw_text) and ('slot', name, spec):
      - `{}`                -> ('slot', '', '')        positional
      - `{x}` / `{x:?}`     -> ('slot', 'x', ':?')     inline capture
      - `{:.2}`             -> ('slot', '', ':.2')     positional with spec
    Literal chunks keep escaped braces (`{{`, `}}`) verbatim so the runtime
    formatter can handle them. Raises ValueError on malformed input.
    """
    parts = []
    buf = []
    i, n = 0, len(fmt)

    def flush():
        if buf:
            parts.append(("lit", "".join(buf)))
            buf.clear()

    while i < n:
        c = fmt[i]
        if c == "{":
            if i + 1 < n and fmt[i + 1] == "{":
                buf.append("{{")
                i += 2
                continue
            j = fmt.find("}", i)
            if j == -1:
                raise ValueError("invalid format string: unmatched `{`")
            content = fmt[i + 1:j]
            if ":" in content:
                name, spec = content.split(":", 1)
                spec = ":" + spec
            else:
                name, spec = content, ""
            if name.isdigit():
                raise ValueError("positional index arguments like `{0}` are not supported in this toy")
            if name and (not (name[0].isalpha() or name[0] == "_")
                         or any(not (ch.isalnum() or ch == "_") for ch in name)):
                raise ValueError(f"invalid format placeholder `{{{content}}}`")
            flush()
            parts.append(("slot", name, spec))
            i = j + 1
        elif c == "}":
            if i + 1 < n and fmt[i + 1] == "}":
                buf.append("}}")
                i += 2
                continue
            buf.append("}")
            i += 1
        else:
            buf.append(c)
            i += 1
    flush()
    return parts


def count_placeholders(fmt):
    """How many positional args a Rust format string consumes."""
    n, i, ln = 0, 0, len(fmt)
    while i < ln:
        c = fmt[i]
        if c == "{":
            if i + 1 < ln and fmt[i + 1] == "{":
                i += 2
                continue
            j = fmt.find("}", i)
            if j == -1:
                break
            n += 1
            i = j + 1
        elif c == "}":
            i += 2 if (i + 1 < ln and fmt[i + 1] == "}") else 1
        else:
            i += 1
    return n


# ------------------------------------------------------------------ records

@dataclass
class Var:
    type: str
    mutable: bool = False
    moved: bool = False
    moved_at: object = None


@dataclass
class FnInfo:
    name: str
    params: list              # list[Param] (self excluded)
    ret: str
    self_kind: Optional[str] = None   # None | 'ref' | 'mut' | 'value'
    target: Optional[str] = None
    body: object = None
    tparams: list = None      # list[TypeParam]: generic fn params, or enclosing impl's
    self_type: Optional[str] = None   # concrete/general Self type for impl items
    trait_name: Optional[str] = None  # set for methods of `impl Trait for Type`


@dataclass
class Borrow:
    name: str
    kind: str                 # 'shared' | 'mut'
    depth: int
    span: object
    holder: Optional[str] = None   # reference variable that carries this borrow, if any


# ------------------------------------------------------------------ checker

class Checker:
    def __init__(self, program):
        self.program = program
        self.errors = []       # accumulated CompileErrors (checker keeps going)
        self.fns = {}          # name -> FnInfo
        self.methods = {}      # (target, name) -> FnInfo
        self.assoc = {}        # (target, name) -> FnInfo
        self.structs = {}      # name -> [(field, type)]
        self.enums = {}        # name -> {variant: [types] | None}
        self.struct_tparams = {}   # name -> list[TypeParam]
        self.enum_tparams = {}     # name -> list[TypeParam]
        self.struct_derives = {}   # name -> set of derives
        self.enum_derives = {}     # name -> set of derives
        self.traits = {}           # trait name -> {method name: FnInfo (signature)}
        self.trait_impls = {}      # trait -> {target type: {method name: FnInfo}}
        self.uses = {}             # local name -> full path tuple (mini-std imports)
        self.cur_tbounds = {}      # type param name -> [bound] in the fn being checked
        self.cur_ret = None        # resolved return type of the fn being checked
        self.fn_info = None
        self.scopes = []
        self.borrows = []
        self.unsafe_depth = 0
        self.loop_second_pass = False
        self.borrow_target = None
        self._uses_cache = {}
        self.closure_outer = []     # stack of id(var) sets for outer captures

    # ---------------------------------------------------------- entrypoint
    def check(self):
        self._collect_traits_guarded()
        self.collect()
        for fn in list(self.fns.values()):
            self._check_one(fn)
        for fn in list(self.methods.values()):
            self._check_one(fn)
        for fn in list(self.assoc.values()):
            self._check_one(fn)
        for by_type in list(self.trait_impls.values()):
            for methods in list(by_type.values()):
                for fn in list(methods.values()):
                    self._check_one(fn)
        return self

    def _check_one(self, fn):
        try:
            self.check_fn(fn)
        except CompileError as e:
            self.errors.append(e)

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
                if b not in BUILTIN_BOUNDS and b not in self.traits:
                    known = ", ".join(f"`{x}`" for x in self.traits)
                    extra = f" or a trait declared here ({known})" if known else ""
                    raise CompileError(
                        f"cannot find trait `{b}` in this scope", code="E0405", span=tp.span,
                        labels=[Label(tp.span, "not found in this scope", True)],
                        note="this toy knows the built-in bounds `Copy`, `Clone`, `PartialOrd`, `Ord` and `Eq`"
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
        for item in self.program.items:
            if not isinstance(item, A.TraitDecl):
                continue
            if item.name in self.traits or item.name in BUILTIN_BOUNDS:
                self.dup_error(item.name, item.span)
            sig = {}
            for m in item.methods:
                if m.name in sig:
                    self.dup_error(m.name, m.span)
                has_self = bool(m.params) and m.params[0].name == "self"
                if not has_self:
                    raise CompileError(
                        "trait methods without `self` are not supported in this toy",
                        span=m.span,
                        labels=[Label(m.span, "trait methods here must take `self`, `&self` or `&mut self`", True)])
                kind = self._self_kind(m.params[0].ty)
                sig[m.name] = FnInfo(m.name, list(m.params[1:]), m.ret,
                                     self_kind=kind, body=None, tparams=[])
            self.traits[item.name] = sig

    MINI_STD = {
        ("std", "cmp", "max"), ("std", "cmp", "min"),
        ("std", "vec", "Vec"),
    }

    def _collect_use(self, item):
        path = tuple(item.path)
        if path not in self.MINI_STD:
            raise CompileError(
                f"unresolved import `{'::'.join(path)}`", code="E0432", span=item.span,
                labels=[Label(item.span, "no such item in this toy's mini-std", True)],
                note="the mini-std only knows `std::cmp::max`, `std::cmp::min` and `std::vec::Vec`")
        if path == ("std", "vec", "Vec"):
            local = item.alias or "Vec"
        else:
            local = item.alias or path[-1]
        self.uses[local] = path

    def collect(self):
        for item in self.program.items:
            if isinstance(item, A.TraitDecl):
                continue
            try:
                self._collect_one(item)
            except CompileError as e:
                self.errors.append(e)

    def _collect_one(self, item):
        if isinstance(item, A.UseDecl):
            self._collect_use(item)
            return
        if isinstance(item, A.FnDecl):
            if item.name in self.fns or item.name in ("Some", "Ok", "Err"):
                self.dup_error(item.name, item.span)
            self._validate_tparams(item.tparams)
            self.fns[item.name] = FnInfo(
                item.name, [p for p in item.params], item.ret, body=item.body,
                tparams=list(item.tparams))
        elif isinstance(item, A.StructDecl):
            self._validate_tparams(item.tparams)
            self.structs[item.name] = list(item.fields)
            self.struct_tparams[item.name] = list(item.tparams)
            self.struct_derives[item.name] = set(getattr(item, "derives", []) or [])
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
                        labels=[Label(item.span, "unsupported generic impl form in this toy", True)])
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
                        "generic methods are not supported in this toy; put the type parameters on the `impl`",
                        span=m.tparams[0].span)
                has_self = bool(m.params) and m.params[0].name == "self"
                if has_self:
                    st = m.params[0].ty
                    kind = "ref" if st == "&Self" else ("mut" if st == "&mut Self" else "value")
                    info = FnInfo(m.name, list(m.params[1:]), m.ret,
                                  self_kind=kind, target=item.target, body=m.body,
                                  tparams=impl_tps, self_type=self_type)
                else:
                    info = FnInfo(m.name, list(m.params), m.ret,
                                  target=item.target, body=m.body,
                                  tparams=impl_tps, self_type=self_type)
                key = (item.target, m.name)
                table = self.methods if has_self else self.assoc
                if key in table or key in (self.methods if not has_self else self.assoc):
                    self.dup_error(m.name, m.span)
                table[key] = info

    def _collect_trait_impl(self, item):
        trait = item.trait_name
        if trait not in self.traits:
            raise CompileError(
                f"cannot find trait `{trait}` in this scope", code="E0405", span=item.span,
                labels=[Label(item.span, "not found in this scope", True)],
                note="declare it first with `trait " + trait + " { ... }`")
        if item.tparams:
            raise CompileError(
                "generic trait impls are not supported in this toy",
                span=item.tparams[0].span,
                labels=[Label(item.span, "generic `impl<T> Trait for Type` is out of scope here", True)])
        target = item.target
        if target not in self.structs and target not in self.enums:
            raise CompileError(
                f"cannot find type `{target}` in this scope", code="E0412", span=item.span)
        if (self.struct_tparams.get(target) or self.enum_tparams.get(target) or []):
            raise CompileError(
                f"trait impls for generic types are not supported in this toy (`{target}` takes type parameters)",
                span=item.span,
                labels=[Label(item.span, "only plain structs/enums can implement traits here", True)])
        by_type = self.trait_impls.setdefault(trait, {})
        if target in by_type:
            raise CompileError(
                f"conflicting implementations of trait `{trait}` for type `{target}`",
                code="E0119", span=item.span,
                labels=[Label(item.span, "conflicting implementation in this scope", True)])
        sig = self.traits[trait]
        subst = {"Self": target}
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
                    "generic methods are not supported in this toy", span=m.tparams[0].span)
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
                exp = subst_type(tp.ty, subst)
                if exp != ip.ty:
                    raise CompileError(
                        f"method `{m.name}` has an incompatible type for trait `{trait}`",
                        code="E0053", span=ip.span,
                        labels=[Label(ip.span, f"expected `{exp}`, found `{ip.ty}`", True)])
            exp_ret = subst_type(tm.ret, subst)
            if exp_ret != m.ret and not (compat(exp_ret, m.ret) and compat(m.ret, exp_ret)):
                raise CompileError(
                    "mismatched types", code="E0308", span=m.span,
                    labels=[Label(m.span, f"expected `{exp_ret}`, found `{m.ret}`", True)],
                    note=f"return type of `{m.name}` in `impl {trait} for {target}`")
            methods[m.name] = FnInfo(m.name, rest, m.ret, self_kind=tm.self_kind,
                                     target=target, body=m.body, tparams=[],
                                     self_type=target, trait_name=trait)
        missing = [name for name in sig if name not in methods]
        if missing:
            names = ", ".join(f"`{x}`" for x in missing)
            raise CompileError(
                f"not all trait items implemented, missing: {names}",
                code="E0046", span=item.span,
                labels=[Label(item.span, f"missing {names} in implementation of `{trait}` for `{target}`", True)])
        by_type[target] = methods

    def dup_error(self, name, span):
        raise CompileError(
            f"the name `{name}` is defined multiple times",
            code="E0428", span=span,
            labels=[Label(span, f"`{name}` redefined here", True)])

    # ---------------------------------------------------------- fn checking
    def check_fn(self, fn):
        self.fn_info = fn
        self.scopes = [{}]
        self.borrows = []
        self.unsafe_depth = 0
        self.loop_second_pass = False
        self.borrow_target = None
        self.closure_outer = []
        self.cur_tbounds = {tp.name: list(tp.bounds) for tp in (fn.tparams or [])}
        self_type = getattr(fn, "self_type", None)
        if fn.self_kind is not None:
            self.scopes[0]["self"] = Var(
                self_type or fn.target, mutable=fn.self_kind in ("mut", "value"))
        selfmap = {"Self": self_type} if self_type else {}
        for p in fn.params:
            self.scopes[0][p.name] = Var(subst_type(p.ty, selfmap), mutable=p.mutable)
        ret_ty = subst_type(fn.ret, selfmap)
        self.cur_ret = ret_ty
        err_before = len(self.errors)
        try:
            tail_t = self.check_block(fn.body)
            if fn.body.tail is not None:
                if not compat(ret_ty, tail_t):
                    self.type_mismatch(ret_ty, base(tail_t), fn.body.tail.span)
            elif ret_ty == "()":
                pass
            elif tail_t == "!" or self.block_diverges(fn.body):
                pass
            elif len(self.errors) > err_before:
                pass        # an error inside the body already explains the missing tail
            else:
                raise CompileError(
                    "mismatched types", code="E0308", span=fn.body.span,
                    labels=[Label(fn.body.span, f"expected `{ret_ty}`, found `()`", True)],
                    note="function has no tail expression and not all control paths return a value")
        finally:
            self.cur_tbounds = {}
            self.cur_ret = None

    # -------------------------------------------------------- flow analysis
    def block_diverges(self, block):
        if block.tail is not None:
            return self.expr_diverges(block.tail)
        if not block.stmts:
            return False
        return self.stmt_diverges(block.stmts[-1])

    def expr_diverges(self, e):
        if isinstance(e, (A.IfExpr, A.IfLetExpr)):
            return (e.els is not None and self.block_diverges(e.then)
                    and self.block_diverges(e.els))
        if isinstance(e, A.MatchExpr):
            return bool(e.arms) and all(self.block_diverges(a.body) for a in e.arms)
        if isinstance(e, A.BlockExpr):
            return self.block_diverges(e.block)
        if isinstance(e, A.Macro) and e.name in ("panic", "unreachable"):
            return True
        return False

    def stmt_diverges(self, s):
        if isinstance(s, A.Return):
            return True
        if isinstance(s, A.Break):
            return True
        if isinstance(s, A.ExprStmt):
            return self.expr_diverges(s.expr)
        if isinstance(s, A.Loop):
            return not self.has_break(s.body)
        if isinstance(s, A.UnsafeStmt):
            return self.block_diverges(s.body)
        return False

    def has_break(self, block):
        for s in block.stmts:
            if isinstance(s, A.Break):
                return True
            if isinstance(s, (A.While, A.Loop, A.For)):
                continue        # breaks inside an inner loop belong to that loop
            if isinstance(s, A.UnsafeStmt) and self.has_break(s.body):
                return True
            if isinstance(s, A.ExprStmt):
                e = s.expr
                if isinstance(e, (A.IfExpr, A.IfLetExpr)):
                    if self.has_break(e.then) or (e.els is not None and self.has_break(e.els)):
                        return True
                if isinstance(e, A.MatchExpr) and any(self.has_break(a.body) for a in e.arms):
                    return True
        return False

    def lookup(self, name):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    # ---------------------------------------------------------- generics
    def type_is_copy(self, t):
        """`is_copy`, but aware of `T: Copy` bounds in the fn being checked."""
        if t in self.cur_tbounds:
            return "Copy" in self.cur_tbounds[t]
        if t.startswith("&"):
            return True
        if t in COPY_PRIMS or is_fn_type(t):
            return True
        if is_tuple(t):
            return all(self.type_is_copy(x) for x in tuple_elems(t))
        if t.startswith("Option<") and t.endswith(">"):
            return self.type_is_copy(t[7:-1])
        if t.startswith("Result<") and t.endswith(">"):
            return all(self.type_is_copy(x) for x in split_args(t[7:-1]))
        return False

    def satisfies_bound(self, ty, bound):
        ty = base(ty)
        if ty == "?" or unknown(ty):
            return True
        if ty in self.cur_tbounds:
            bs = self.cur_tbounds[ty]
            if bound in bs:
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
            return ty in ("i64", "f64", "char", "str", "String")
        if bound in ("Ord", "Eq"):
            return ty in ("i64", "char", "str", "String")
        return False

    def check_tp_bounds(self, tparams, tmap, span):
        """Enforce `T: Bound` for each type parameter bound by `tmap`."""
        for tp in tparams:
            if tp.name not in tmap:
                continue
            ty = tmap[tp.name]
            for b in tp.bounds:
                if not self.satisfies_bound(ty, b):
                    raise CompileError(
                        f"the trait bound `{base(ty)}: {b}` is not satisfied",
                        code="E0277", span=span,
                        labels=[Label(span, f"`{base(ty)}` does not implement `{b}` in this toy", True)],
                        note=f"required by type parameter `{tp.name}: {b}`")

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
                        labels=[Label(span, f"`{base(a)}` does not implement `{b}` in this toy", True)],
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
        if pat.startswith("&"):
            self.unify(base(pat), base(act), tmap, tnames, span)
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
        for p, a in zip(fn.params, args):
            pat = subst_type(p.ty, selfmap)
            hint_p = pat if not mentions_typevar(pat, tnames) else None
            t = self.check_expr(a, hint=hint_p)
            self.unify(pat, t, tmap, tnames, a.span)
            if not p.ty.startswith("&"):
                self.move_if_needed(a)
        ret_raw = subst_type(fn.ret, selfmap)
        if hint is not None and any(n not in tmap for n in tnames):
            hh, hargs = type_head(base(hint))
            rh, rargs = type_head(ret_raw)
            if hh == rh and hargs is not None and rargs is not None and len(hargs) == len(rargs):
                self.unify(ret_raw, base(hint), tmap, tnames, e.span)
        self.check_tp_bounds(fn.tparams, tmap, e.span)
        missing = [n for n in tnames if n not in tmap]
        if missing:
            names = ", ".join(f"`{m}`" for m in missing)
            raise CompileError(
                "type annotations needed", code="E0282", span=e.span,
                labels=[Label(e.span, f"cannot infer type parameter {names}", True)],
                help="this toy has no turbofish; pass an argument or annotate the binding to pin the type")
        return subst_type(ret_raw, tmap)

    # ---------------------------------------------------------- diagnostics
    def type_mismatch(self, expected, found, span, title="mismatched types"):
        raise CompileError(
            title, code="E0308",
            labels=[Label(span, f"expected `{expected}`, found `{found}`", True)])

    def moved_use_error(self, name, var, span, verb="use"):
        if verb == "use":
            title = f"use of moved value: `{name}`"
            used_msg = "value used here after move"
        else:
            title = f"borrow of moved value: `{name}`"
            used_msg = "value borrowed here after move"
        labels = []
        if var.moved_at is not None:
            m = "value moved here, in previous iteration of loop" if self.loop_second_pass else "value moved here"
            labels.append(Label(var.moved_at, m, False))
        labels.append(Label(span, used_msg, True))
        raise CompileError(
            title, code="E0382", labels=labels,
            note=f"move occurs because `{name}` has type `{var.type}`, which does not implement the `Copy` trait",
            help="consider cloning the value if the performance cost is acceptable: `...clone()`")

    def no_method(self, name, ty, span):
        raise CompileError(
            f"no method named `{name}` found for type `{ty}` in the current scope",
            code="E0599", span=span)

    # ------------------------------------------------------ move / lifetime
    def snapshot_moved(self):
        return [(scope, n, v.moved, v.moved_at)
                for scope in self.scopes for n, v in scope.items()]

    def restore_moved(self, snap):
        for scope, n, moved, at in snap:
            if n in scope:
                scope[n].moved = moved
                scope[n].moved_at = at

    def merge_moved(self, snap, a, b):
        ma = {(id(s), n): (m, at) for s, n, m, at in a}
        mb = {(id(s), n): (m, at) for s, n, m, at in b}
        for scope, n, _, _ in snap:
            if n not in scope:
                continue
            key = (id(scope), n)
            (m1, at1), (m2, at2) = ma.get(key, (False, None)), mb.get(key, (False, None))
            scope[n].moved = m1 or m2
            scope[n].moved_at = at1 if m1 else (at2 if m2 else None)

    def move_if_needed(self, e):
        if not isinstance(e, A.Ident) or e.name == "self":
            return
        var = self.lookup(e.name)
        if var is None or self.type_is_copy(var.type):
            return
        if self.closure_outer:
            vid = id(var)
            if any(vid in s for s in self.closure_outer):
                # captured by a closure: the closure reads it later, so reading
                # it here must not count as a move out of the outer binding
                if var.moved and not self.unsafe_depth:
                    self.moved_use_error(e.name, var, e.span)
                return
        if var.moved and not self.unsafe_depth:
            self.moved_use_error(e.name, var, e.span)
        if self.unsafe_depth:
            # inside `unsafe`, ownership is your problem. (that is the joke)
            return
        active = [b for b in self.borrows if b.name == e.name]
        if active:
            b = active[0]
            raise CompileError(
                f"cannot move out of `{e.name}` because it is borrowed",
                code="E0505",
                labels=[Label(b.span, f"borrow of `{e.name}` occurs here", False),
                        Label(e.span, f"move out of `{e.name}` occurs here", True)])
        var.moved = True
        var.moved_at = e.span

    def borrow_shared(self, name, span, holder=None):
        if self.unsafe_depth:
            return
        var = self.lookup(name)
        if var is None:
            return
        if var.moved:
            self.moved_use_error(name, var, span, verb="borrow")
        for b in self.borrows:
            if b.name == name and b.kind == "mut":
                raise CompileError(
                    f"cannot borrow `{name}` as immutable because it is also borrowed as mutable",
                    code="E0502",
                    labels=[Label(b.span, "mutable borrow occurs here", False),
                            Label(span, "immutable borrow occurs here", True)])
        self.borrows.append(Borrow(name, "shared", len(self.scopes), span, holder))

    def borrow_mut(self, name, span, holder=None):
        if self.unsafe_depth:
            return
        var = self.lookup(name)
        if var is None:
            return
        if var.moved:
            self.moved_use_error(name, var, span, verb="borrow")
        if not var.mutable:
            raise CompileError(
                f"cannot borrow `{name}` as mutable, as it is not declared as mutable",
                code="E0596",
                labels=[Label(span, f"cannot borrow `{name}` as mutable", True)],
                help=f"consider changing this to be mutable: `let mut {name} = ...`")
        active = [b for b in self.borrows if b.name == name]
        if active:
            if any(b.kind == "mut" for b in active):
                b = next(b for b in active if b.kind == "mut")
                raise CompileError(
                    f"cannot borrow `{name}` as mutable more than once at a time",
                    code="E0499",
                    labels=[Label(b.span, "first mutable borrow occurs here", False),
                            Label(span, "second mutable borrow occurs here", True)])
            b = active[0]
            raise CompileError(
                f"cannot borrow `{name}` as mutable because it is also borrowed as immutable",
                code="E0502",
                labels=[Label(b.span, "immutable borrow occurs here", False),
                        Label(span, "mutable borrow occurs here", True)])
        self.borrows.append(Borrow(name, "mut", len(self.scopes), span, holder))

    def require_mut_borrow(self, recv):
        """Implicit `&mut` borrow for a mutating method call (temporary)."""
        if self.unsafe_depth:
            return
        root = recv
        while isinstance(root, A.Field):
            root = root.recv
        if isinstance(root, A.Ident) and root.name != "self":
            name = root.name
            var = self.lookup(name)
            if var is None:
                return
            if not var.mutable:
                raise CompileError(
                    f"cannot borrow `{name}` as mutable, as it is not declared as mutable",
                    code="E0596",
                    labels=[Label(recv.span, f"cannot borrow `{name}` as mutable", True)],
                    help=f"consider changing this to be mutable: `let mut {name} = ...`")
            active = [b for b in self.borrows if b.name == name]
            for b in active:
                if b.kind == "mut":
                    raise CompileError(
                        f"cannot borrow `{name}` as mutable more than once at a time",
                        code="E0499",
                        labels=[Label(b.span, "first mutable borrow occurs here", False),
                                Label(recv.span, "second mutable borrow occurs here", True)])
            for b in active:
                raise CompileError(
                    f"cannot borrow `{name}` as mutable because it is also borrowed as immutable",
                    code="E0502",
                    labels=[Label(b.span, "immutable borrow occurs here", False),
                            Label(recv.span, "mutable borrow occurs here", True)])

    # --------------------------------------------------------------- blocks
    def _block_uses(self, block):
        """name -> index of the last statement (tail = len(stmts)) that mentions
        it. Used by NLL-lite: a borrow carried by `r` dies after that statement."""
        key = id(block)
        cached = self._uses_cache.get(key)
        if cached is not None:
            return cached
        uses = {}
        for i, s in enumerate(block.stmts):
            for n in self._names_in(s):
                uses[n] = i
        if block.tail is not None:
            for n in self._names_in(block.tail):
                uses[n] = len(block.stmts)
        self._uses_cache[key] = uses
        return uses

    def _names_in(self, node):
        import dataclasses
        out = set()

        def walk(x):
            if isinstance(x, A.Ident):
                out.add(x.name)
            elif isinstance(x, (A.PatIdent, A.PatAt)):
                out.add(x.name)
            elif isinstance(x, A.LetPat):
                if x.name:
                    out.add(x.name)
            elif isinstance(x, A.Let):
                if x.name:
                    out.add(x.name)
            if dataclasses.is_dataclass(x) and not isinstance(x, type):
                for f in dataclasses.fields(x):
                    walk(getattr(x, f.name))
            elif isinstance(x, (list, tuple)):
                for y in x:
                    walk(y)

        walk(node)
        return out

    def _expire_borrows(self, uses, idx):
        """Drop borrows whose reference variable has had its last use."""
        if not self.borrows:
            return
        self.borrows = [
            b for b in self.borrows
            if b.holder is None or uses.get(b.holder, -1) > idx
        ]

    def check_block(self, block):
        self.scopes.append({})
        depth = len(self.scopes)
        uses = self._block_uses(block)
        try:
            for i, s in enumerate(block.stmts):
                try:
                    self.check_stmt(s)
                except CompileError as err:
                    self.errors.append(err)
                self._expire_borrows(uses, i)
            if block.tail is not None:
                try:
                    return self.check_expr(block.tail)
                except CompileError as err:
                    self.errors.append(err)
                    return "?"
            if block.stmts and self.stmt_diverges(block.stmts[-1]):
                return "!"
            return "()"
        finally:
            self.borrows = [b for b in self.borrows if b.depth < depth]
            self.scopes.pop()

    def _merge_snap(self, a, b):
        """Pure merge of two moved-state snapshots: moved if moved in either."""
        ma = {(id(s), n): (m, at) for s, n, m, at in a}
        out = []
        for s, n, m, at in b:
            m2, at2 = ma.get((id(s), n), (False, None))
            if m:
                out.append((s, n, m, at))
            elif m2:
                out.append((s, n, m2, at2))
            else:
                out.append((s, n, False, None))
        return out

    def _loop_two_passes(self, pass_fn, entry=None):
        """Check a loop body twice.

        The second pass runs with the moved-state left behind by the first one,
        so a value moved in one iteration and used again is reported as
        `use of moved value ... in a previous iteration of the loop`. Variables
        declared inside the loop (loop var, pattern bindings, body locals) are
        fresh on every iteration, so their moved flag is reset between passes.
        Returns the entry snapshot and the snapshot after the second pass.
        """
        if entry is None:
            entry = self.snapshot_moved()
        entry_keys = {(id(s), n) for s, n, _, _ in entry}

        def iter_snap():
            out = []
            for s, n, m, at in self.snapshot_moved():
                if (id(s), n) in entry_keys:
                    out.append((s, n, m, at))
                else:
                    out.append((s, n, False, None))
            return out

        pass_fn()
        after1 = iter_snap()
        self.restore_moved(after1)
        self.loop_second_pass = True
        try:
            pass_fn()
        finally:
            self.loop_second_pass = False
        after2 = iter_snap()
        return entry, after2

    # ----------------------------------------------------------- statements
    def check_stmt(self, s):
        if isinstance(s, A.Let):
            self.check_let(s)
        elif isinstance(s, A.ExprStmt):
            self.check_expr(s.expr)
        elif isinstance(s, A.Return):
            self.check_return(s)
        elif isinstance(s, A.While):
            self.check_while(s)
        elif isinstance(s, A.WhileLet):
            self.check_while_let(s)
        elif isinstance(s, A.Loop):
            self.check_loop(s)
        elif isinstance(s, A.For):
            self.check_for(s)
        elif isinstance(s, (A.Break, A.Continue)):
            pass
        elif isinstance(s, A.UnsafeStmt):
            self.unsafe_depth += 1
            try:
                self.check_block(s.body)
            finally:
                self.unsafe_depth -= 1
        else:
            raise CompileError(f"unsupported statement: {type(s).__name__}", span=getattr(s, "span", None))

    def check_let(self, s):
        hint = s.ty
        prev_target = self.borrow_target
        self.borrow_target = s.name if (s.pat is None and s.name and s.name != "_") else None
        try:
            t = self.check_expr(s.value, hint=hint)
        finally:
            self.borrow_target = prev_target
        if hint is not None:
            if not compat(hint, t):
                self.type_mismatch(hint, base(t), s.value.span)
            t = hint
        else:
            t = norm_unknown(t, hint)
            if unknown(t):
                shown = s.name if s.pat is None else "(..)"
                raise CompileError(
                    "type annotations needed", code="E0282", span=s.span,
                    labels=[Label(s.span, "cannot infer type", True)],
                    help=f"add a type annotation: `let {shown}: i64 = ...`")
        if s.pat is not None:
            self.move_if_needed(s.value)
            self._bind_let_pat(s.pat, base(t))
            return
        if s.name == "_":
            self.move_if_needed(s.value)
            return
        if isinstance(s.value, A.Ident):
            # `let s = r;` copies a reference: the new binding carries the same
            # borrows as the old one (so the borrow outlives `r`'s last use)
            for b in list(self.borrows):
                if b.holder == s.value.name:
                    self.borrows.append(
                        Borrow(b.name, b.kind, len(self.scopes), b.span, holder=s.name))
        self.move_if_needed(s.value)
        self.scopes[-1][s.name] = Var(t, s.mutable)

    def _bind_let_pat(self, pat, t):
        if pat.items is None:
            if pat.name == "_":
                return
            self.scopes[-1][pat.name] = Var(t, pat.mutable)
            return
        elems = tuple_elems(t)
        if not is_tuple(t) and t != "()":
            self.type_mismatch("(..)", t, pat.span)
        if len(elems) != len(pat.items):
            raise CompileError(
                f"this pattern has {len(pat.items)} field{'s' if len(pat.items) != 1 else ''}, "
                f"but the value has {len(elems)}",
                code="E0023", span=pat.span)
        for item, et in zip(pat.items, elems):
            if item.items is not None:
                raise CompileError(
                    "nested tuple patterns in `let` are not supported in this toy",
                    span=item.span)
            if item.name == "_":
                continue
            self.scopes[-1][item.name] = Var(et, item.mutable)

    def check_return(self, s):
        ret = getattr(self, "cur_ret", None) or self.fn_info.ret
        if s.expr is None:
            if ret != "()":
                self.type_mismatch(ret, "()", s.span)
            return
        t = self.check_expr(s.expr, hint=ret)
        if not compat(ret, t):
            self.type_mismatch(ret, base(t), s.expr.span)
        self.move_if_needed(s.expr)

    def check_while(self, s):
        def one_pass():
            marker = len(self.borrows)
            try:
                t = self.check_expr(s.cond)
                if base(t) != "bool":
                    self.type_mismatch("bool", base(t), s.cond.span)
                self.check_block(s.body)
            finally:
                del self.borrows[marker:]
        entry, after = self._loop_two_passes(one_pass)
        self.restore_moved(self._merge_snap(entry, after))

    def check_loop(self, s):
        def one_pass():
            marker = len(self.borrows)
            try:
                self.check_block(s.body)
            finally:
                del self.borrows[marker:]
        entry, after = self._loop_two_passes(one_pass)
        self.restore_moved(self._merge_snap(entry, after))

    def check_while_let(self, s):
        self.scopes.append({})
        try:
            def one_pass():
                marker = len(self.borrows)
                try:
                    t = base(self.check_expr(s.value))
                    self._check_pattern(s.pattern, t)
                    if self._pat_moves(s.pattern):
                        self.move_if_needed(s.value)
                    self.check_block(s.body)
                finally:
                    del self.borrows[marker:]
            entry, after = self._loop_two_passes(one_pass)
        finally:
            self.scopes.pop()
        self.restore_moved(self._merge_snap(entry, after))

    def check_for(self, s):
        it = s.iter
        elem = None
        marker = len(self.borrows)
        if isinstance(it, A.Range):
            a = self.check_expr(it.start)
            b = self.check_expr(it.end)
            if base(a) != "i64":
                self.type_mismatch("i64", base(a), it.start.span)
            if base(b) != "i64":
                self.type_mismatch("i64", base(b), it.end.span)
            elem = "i64"
        elif isinstance(it, A.Unary) and it.op in ("&", "&mut"):
            inner = it.expr
            if isinstance(inner, A.Ident):
                if it.op == "&":
                    self.borrow_shared(inner.name, it.span)
                else:
                    self.borrow_mut(inner.name, it.span)
            bt = base(self.check_expr(inner))
            elem = self._iter_elem(bt, it.span)
        else:
            t = self.check_expr(it)
            bt = base(t)
            elem = self._iter_elem(bt, it.span)
            if bt.startswith("Vec<") or bt == "String":
                self.move_if_needed(it)
        entry = self.snapshot_moved()
        self.scopes.append({})
        try:
            if s.pat is not None:
                self._check_pattern(s.pat, elem)
            else:
                self.scopes[-1][s.var] = Var(elem, False)
            entry, after = self._loop_two_passes(
                lambda: self.check_block(s.body), entry=entry)
        finally:
            self.scopes.pop()
            del self.borrows[marker:]
        self.restore_moved(self._merge_snap(entry, after))

    def _iter_elem(self, bt, span):
        if bt.startswith("Vec<") and bt.endswith(">"):
            return bt[4:-1]
        if bt in ("str", "String"):
            return "str"
        if bt.startswith("Iter<") and bt.endswith(">"):
            return bt[5:-1]
        if bt == "Chars":
            return "char"
        raise CompileError(
            f"`{bt}` is not an iterator", code="E0277", span=span,
            note="this toy iterates over ranges, Vec<T>, strings, &v, v.iter(), v.chars() and iterator adapters")

    # ---------------------------------------------------------- expressions
    def check_expr(self, e, hint=None):
        t = self._check_expr(e, hint)
        e.ty = t
        return t

    def _check_expr(self, e, hint=None):
        if isinstance(e, A.IntLit):
            return "i64"
        if isinstance(e, A.FloatLit):
            return "f64"
        if isinstance(e, A.StrLit):
            return "str"
        if isinstance(e, A.CharLit):
            return "char"
        if isinstance(e, A.BoolLit):
            return "bool"
        if isinstance(e, A.Ident):
            return self._check_ident(e)
        if isinstance(e, A.Path):
            return self._check_path(e, hint)
        if isinstance(e, A.Unary):
            return self._check_unary(e)
        if isinstance(e, A.Binary):
            return self._check_binary(e)
        if isinstance(e, A.Call):
            return self._check_call(e, hint)
        if isinstance(e, A.MethodCall):
            return self._check_method(e)
        if isinstance(e, A.Field):
            return self._check_field(e)
        if isinstance(e, A.Index):
            return self._check_index(e)
        if isinstance(e, A.Macro):
            return self._check_macro(e)
        if isinstance(e, A.StructLit):
            return self._check_struct_lit(e, hint)
        if isinstance(e, A.IfExpr):
            return self._check_if(e)
        if isinstance(e, A.IfLetExpr):
            return self._check_if_let(e)
        if isinstance(e, A.BlockExpr):
            return self.check_block(e.block)
        if isinstance(e, A.TryExpr):
            return self._check_try(e)
        if isinstance(e, A.TupleLit):
            return self._check_tuple(e)
        if isinstance(e, A.MatchExpr):
            return self._check_match(e)
        if isinstance(e, A.Closure):
            return self._check_closure(e, hint=hint)
        if isinstance(e, A.Assign):
            return self._check_assign(e)
        if isinstance(e, A.Range):
            raise CompileError(
                "range expressions are only supported as the iterable of a `for` loop in this toy",
                span=e.span)
        raise CompileError(f"unsupported expression: {type(e).__name__}", span=getattr(e, "span", None))

    def _check_ident(self, e):
        var = self.lookup(e.name)
        if var is not None:
            if var.moved and not self.unsafe_depth:
                self.moved_use_error(e.name, var, e.span)
            return var.type
        if e.name == "None":
            return "Option<?>"
        if e.name == "self":
            raise CompileError("`self` is only available inside methods", code="E0424", span=e.span)
        raise CompileError(
            f"cannot find value `{e.name}` in this scope", code="E0425",
            span=e.span, labels=[Label(e.span, "not found in this scope", True)])

    def _check_path(self, e, hint=None):
        parts = e.parts
        if len(parts) == 2 and parts[0] in self.enums:
            variants = self.enums[parts[0]]
            if parts[1] not in variants:
                raise CompileError(
                    f"no variant named `{parts[1]}` found for enum `{parts[0]}`",
                    code="E0599", span=e.span)
            if variants[parts[1]] is not None:
                n = len(variants[parts[1]])
                raise CompileError(
                    f"enum variant `{parts[0]}::{parts[1]}` takes {n} field{'s' if n != 1 else ''}, not zero",
                    code="E0061", span=e.span)
            decl_tps = self.enum_tparams.get(parts[0]) or []
            if decl_tps:
                names = [tp.name for tp in decl_tps]
                if hint is not None:
                    hh, hargs = type_head(base(hint))
                    if hh == parts[0] and hargs is not None and len(hargs) == len(names):
                        self.check_type_bounds(parts[0], hargs, e.span)
                        return f"{parts[0]}<{','.join(hargs)}>"
                return f"{parts[0]}<?>"
            return parts[0]
        raise CompileError(
            f"cannot find value `{'::'.join(parts)}` in this scope",
            code="E0425", span=e.span)

    def _check_unary(self, e):
        op = e.op
        if op == "-":
            t = base(self.check_expr(e.expr))
            if t not in ("i64", "f64"):
                self.type_mismatch("i64", t, e.expr.span)
            return t
        if op == "!":
            t = base(self.check_expr(e.expr))
            if t != "bool":
                self.type_mismatch("bool", t, e.expr.span)
            return "bool"
        if op == "*":
            t = self.check_expr(e.expr)
            if t.startswith("&mut "):
                return t[5:]
            if t.startswith("&"):
                return t[1:]
            raise CompileError(f"type `{t}` cannot be dereferenced", code="E0614", span=e.span)
        if op == "&":
            inner = e.expr
            if isinstance(inner, A.Ident):
                var = self.lookup(inner.name)
                if var is None:
                    raise CompileError(f"cannot find value `{inner.name}` in this scope",
                                       code="E0425", span=inner.span)
                self.borrow_shared(inner.name, e.span, holder=self.borrow_target)
                return "&" + var.type
            return "&" + base(self.check_expr(inner))
        if op == "&mut":
            inner = e.expr
            if isinstance(inner, A.Ident):
                var = self.lookup(inner.name)
                if var is None:
                    raise CompileError(f"cannot find value `{inner.name}` in this scope",
                                       code="E0425", span=inner.span)
                self.borrow_mut(inner.name, e.span, holder=self.borrow_target)
                return "&mut " + var.type
            return "&mut " + base(self.check_expr(inner))
        raise CompileError(f"unsupported unary operator `{op}`")

    def _check_binary(self, e):
        op = e.op
        lt = base(self.check_expr(e.left))
        rt = base(self.check_expr(e.right))
        if op in ("+", "-", "*", "/", "%"):
            if op == "+" and lt in ("String", "str") and rt in ("String", "str"):
                # `String + &str` consumes the left-hand String (and a String rhs)
                if lt == "String":
                    self.move_if_needed(e.left)
                if rt == "String":
                    self.move_if_needed(e.right)
                return "String"
            if lt == rt and lt in self.cur_tbounds and lt not in ("i64", "f64"):
                raise CompileError(
                    f"cannot apply operator `{op}` to type parameter `{lt}` in this toy",
                    code="E0369", span=e.span,
                    labels=[Label(e.left.span, f"`{lt}` is an unconstrained type parameter here", True)],
                    note="this toy only knows the builtin bounds `Copy`, `Clone`, `PartialOrd`, `Ord` and `Eq`")
            if lt == rt and lt in ("i64", "f64"):
                return lt
            self.type_mismatch(lt, rt, e.right.span)
        if op in ("==", "!="):
            if compat(lt, rt) or compat(rt, lt):
                return "bool"
            self.type_mismatch(lt, rt, e.right.span)
        if op in ("<", ">", "<=", ">="):
            if lt == rt and (lt in ("i64", "f64", "char")
                             or (lt in self.cur_tbounds and self.satisfies_bound(lt, "PartialOrd"))):
                return "bool"
            if lt in ("str", "String") and rt in ("str", "String"):
                return "bool"
            if lt == rt and lt in self.cur_tbounds:
                raise CompileError(
                    f"cannot apply operator `{op}` to type parameter `{lt}` in this toy",
                    code="E0369", span=e.span,
                    labels=[Label(e.left.span, f"`{lt}` is not known to be ordered here", True)],
                    help=f"consider adding a bound: `{lt}: PartialOrd`")
            self.type_mismatch(lt, rt, e.right.span)
        if op in ("&&", "||"):
            if lt != "bool":
                self.type_mismatch("bool", lt, e.left.span)
            if rt != "bool":
                self.type_mismatch("bool", rt, e.right.span)
            return "bool"
        raise CompileError(f"unsupported binary operator `{op}`")

    def _check_call(self, e, hint=None):
        # borrows created by call arguments are temporaries: they end with the call
        marker = len(self.borrows)
        try:
            return self._check_call_inner(e, hint)
        finally:
            del self.borrows[marker:]

    def _check_call_inner(self, e, hint=None):
        callee, args = e.callee, e.args
        if isinstance(callee, A.Ident):
            name = callee.name
            cvar = self.lookup(name)
            if cvar is not None and is_fn_type(cvar.type):
                if cvar.moved and not self.unsafe_depth:
                    self.moved_use_error(name, cvar, callee.span)
                ptys, rty = fn_type_parts(cvar.type)
                if len(args) != len(ptys):
                    self._arity(len(ptys), args, e, f"closure `{name}`")
                for pt, a in zip(ptys, args):
                    t = self.check_expr(a, hint=pt)
                    if not compat(pt, t):
                        self.type_mismatch(pt, base(t), a.span)
                    self.move_if_needed(a)
                e.call_kind = "closure_call"
                return rty
            if name == "Some":
                self._arity(1, args, e, "this function")
                t = self.check_expr(args[0])
                self.move_if_needed(args[0])
                e.call_kind = "some"
                return f"Option<{t}>"
            if name == "Ok":
                self._arity(1, args, e, "this function")
                t = self.check_expr(args[0])
                self.move_if_needed(args[0])
                e.call_kind = "ok"
                return f"Result<{t},?>"
            if name == "Err":
                self._arity(1, args, e, "this function")
                t = self.check_expr(args[0])
                self.move_if_needed(args[0])
                e.call_kind = "err"
                return f"Result<?,{t}>"
            fn = self.fns.get(name)
            if fn is None:
                path = self.uses.get(name)
                if path is not None:
                    return self._check_mini_std_call(path, args, e)
                raise CompileError(
                    f"cannot find function `{name}` in this scope", code="E0425", span=callee.span)
            if fn.tparams:
                e.call_kind = "fn"
                return self._check_generic_call(fn, args, e, hint=hint)
            self._check_call_args(fn, args, e)
            e.call_kind = "fn"
            return fn.ret
        if isinstance(callee, A.Path):
            parts = callee.parts
            if tuple(parts) in (("std", "cmp", "max"), ("std", "cmp", "min")):
                return self._check_mini_std_call(tuple(parts), args, e)
            if parts == ["Vec", "from"]:
                self._arity(1, args, e, "function `Vec::from`")
                t = base(self.check_expr(args[0]))
                if not (t.startswith("Vec<") and t.endswith(">")):
                    raise CompileError(
                        f"the trait bound `Vec<_>: From<{t}>` is not satisfied",
                        code="E0277", span=e.span,
                        labels=[Label(e.span, f"`{t}` cannot be converted into a `Vec` in this toy", True)],
                        note="this toy only supports `Vec::from` on another `Vec`")
                self.move_if_needed(args[0])
                e.call_kind = "vec_from"
                return t
            if parts == ["String", "from"]:
                self._arity(1, args, e, "function `String::from`")
                t = base(self.check_expr(args[0]))
                if t not in ("str", "String"):
                    self.type_mismatch("&str", t, args[0].span)
                e.call_kind = "string_from"
                return "String"
            if parts == ["Vec", "new"]:
                self._arity(0, args, e, "function `Vec::new`")
                e.call_kind = "vec_new"
                return "Vec<?>"
            if parts == ["Vec", "with_capacity"]:
                self._arity(1, args, e, "function `Vec::with_capacity`")
                t = base(self.check_expr(args[0]))
                if t != "i64":
                    self.type_mismatch("i64", t, args[0].span)
                e.call_kind = "vec_new"
                return "Vec<?>"
            if len(parts) == 2 and parts[0] in self.enums and parts[1] in self.enums[parts[0]]:
                en, vn = parts
                variants = self.enums[en]
                fts = variants[vn] or []
                self._arity(len(fts), args, e, f"enum variant `{en}::{vn}`")
                decl_tps = self.enum_tparams.get(en) or []
                tnames = [tp.name for tp in decl_tps]
                tmap = {}
                for ft, a in zip(fts, args):
                    hint_f = ft if not mentions_typevar(ft, tnames) else None
                    t = self.check_expr(a, hint=hint_f)
                    self.unify(ft, t, tmap, tnames, a.span)
                    self.move_if_needed(a)
                if tnames:
                    if hint is not None and any(n not in tmap for n in tnames):
                        hh, hargs = type_head(base(hint))
                        if hh == en and hargs is not None and len(hargs) == len(tnames):
                            self.unify(en + "<" + ",".join(tnames) + ">", base(hint),
                                       tmap, tnames, e.span)
                    missing = [n for n in tnames if n not in tmap]
                    if missing:
                        names = ", ".join(f"`{m}`" for m in missing)
                        raise CompileError(
                            "type annotations needed", code="E0282", span=e.span,
                            labels=[Label(e.span, f"cannot infer type parameter {names}", True)],
                            help=f"this toy has no turbofish; annotate the binding, e.g. `let x: {en}<i64> = ...`")
                    self.check_tp_bounds(decl_tps, tmap, e.span)
                    res_t = en + "<" + ",".join(subst_type(n, tmap) for n in tnames) + ">"
                    self.check_type_bounds(en, type_head(res_t)[1], e.span)
                    e.call_kind = "enum_variant"
                    return res_t
                e.call_kind = "enum_variant"
                return en
            if len(parts) == 2 and (parts[0], parts[1]) in self.assoc:
                fn = self.assoc[(parts[0], parts[1])]
                if fn.tparams:
                    e.call_kind = "assoc"
                    selfmap = {"Self": fn.self_type} if fn.self_type else {}
                    return self._check_generic_call(fn, args, e, selfmap=selfmap, hint=hint)
                self._check_call_args(fn, args, e)
                e.call_kind = "assoc"
                return fn.ret
            if len(parts) == 2 and parts[0] in self.enums:
                en, vn = parts
                raise CompileError(
                    f"no variant named `{vn}` found for enum `{en}`", code="E0599", span=callee.span)
            raise CompileError(
                f"cannot find function `{'::'.join(parts)}` in this scope",
                code="E0425", span=callee.span)
        self.check_expr(callee)
        raise CompileError("this expression is not callable", code="E0618", span=e.span)

    def _check_mini_std_call(self, path, args, e):
        name = path[-1]
        if path in (("std", "cmp", "max"), ("std", "cmp", "min")):
            self._arity(2, args, e, f"function `std::cmp::{name}`")
            t1 = base(self.check_expr(args[0]))
            t2 = base(self.check_expr(args[1]))
            if t1 != t2:
                self.type_mismatch(t1, t2, args[1].span)
            if t1 not in ("i64", "f64", "char", "str", "String"):
                self.type_mismatch("i64", t1, args[0].span)
            self.move_if_needed(args[0])
            self.move_if_needed(args[1])
            e.call_kind = "builtin_fn"
            e.builtin_fn = name
            return t1
        if path == ("std", "vec", "Vec"):
            raise CompileError("`Vec` is a type, not a function", span=e.span)
        raise CompileError(
            f"cannot find function `{'::'.join(path)}` in this scope",
            code="E0425", span=e.span)

    def _arity(self, expected, args, e, what):
        if len(args) != expected:
            was = "was" if len(args) == 1 else "were"
            supplied = len(args)
            raise CompileError(
                f"{what} takes {expected} argument{'s' if expected != 1 else ''} but {supplied} {was} supplied",
                code="E0061", span=e.span,
                labels=[Label(e.span, f"expected {expected} argument{'s' if expected != 1 else ''}, found {supplied}", True)])

    def _check_call_args(self, fn, args, e, subst=None):
        if len(args) != len(fn.params):
            self._arity(len(fn.params), args, e, f"function `{fn.name}`")
        for p, a in zip(fn.params, args):
            pty = subst_type(p.ty, subst or {})
            t = self.check_expr(a, hint=pty)
            if not compat(pty, t):
                self.type_mismatch(pty, base(t), a.span)
            if not p.ty.startswith("&"):
                self.move_if_needed(a)

    def _trait_method_candidates(self, head, name):
        """Trait methods named `name` visible for a receiver of type `head`
        (a type variable with bounds, or a concrete type with trait impls)."""
        hits = []
        if head in self.cur_tbounds:
            for t in self.cur_tbounds[head]:
                if t in self.traits and name in self.traits[t]:
                    hits.append((t, self.traits[t][name]))
            return hits
        for t, by_type in self.trait_impls.items():
            if t in self.traits and head in by_type and name in self.traits[t]:
                hits.append((t, self.traits[t][name]))
        return hits

    def _check_method(self, e):
        marker = len(self.borrows)
        try:
            return self._check_method_inner(e)
        finally:
            del self.borrows[marker:]

    def _check_method_inner(self, e):
        recv, name, args = e.recv, e.name, e.args
        rt = base(self.check_expr(recv))
        head, rargs = type_head(rt)
        if (head, name) in self.methods:
            fn = self.methods[(head, name)]
            if fn.self_kind == "mut":
                self.require_mut_borrow(recv)
            subst = {"Self": rt}
            if fn.tparams:
                decl_tps = (self.struct_tparams.get(fn.target)
                            or self.enum_tparams.get(fn.target) or [])
                r_args = rargs if rargs is not None else ["?" for _ in decl_tps]
                if len(r_args) == len(decl_tps):
                    for tp, ra in zip(decl_tps, r_args):
                        subst[tp.name] = ra
            self.check_tp_bounds(fn.tparams, subst, e.span)
            self._check_call_args(fn, args, e, subst=subst)
            e.call_kind = "method"
            e.method_target = head
            return subst_type(fn.ret, subst)
        trait_hit = self._trait_method_candidates(head, name)
        if len(trait_hit) > 1:
            names = ", ".join(f"`{t}`" for t, _ in trait_hit)
            raise CompileError(
                "multiple applicable items in scope", code="E0034", span=e.span,
                labels=[Label(e.span, f"multiple `{name}` candidates found for type `{rt}`", True)],
                note=f"candidate traits: {names}")
        if len(trait_hit) == 1:
            trait_name, tm = trait_hit[0]
            if tm.self_kind == "mut":
                self.require_mut_borrow(recv)
            subst = {"Self": rt if head not in self.cur_tbounds else head}
            self._check_call_args(tm, args, e, subst=subst)
            e.call_kind = "trait_method"
            e.trait_name = trait_name
            e.method_target = head
            return subst_type(tm.ret, subst)
        if head in self.structs or head in self.enums:
            if name == "clone":
                self._arity(0, args, e, "method `clone`")
                derives = self.struct_derives.get(head) or self.enum_derives.get(head) or set()
                if "Clone" not in derives:
                    raise CompileError(
                        f"no method named `clone` found for type `{rt}` in the current scope",
                        code="E0599", span=e.span,
                        labels=[Label(e.span, f"the trait `Clone` is not implemented for `{head}`", True)],
                        help=f"add `#[derive(Clone)]` above the declaration of `{head}`")
                e.call_kind = "builtin"
                return rt
            self.no_method(name, rt, e.span)

        if rt.startswith("Vec<") and rt.endswith(">"):
            elem = rt[4:-1]
            if name == "push":
                self._arity(1, args, e, "method `push`")
                self.require_mut_borrow(recv)
                t = self.check_expr(args[0])
                if not compat(elem, t):
                    self.type_mismatch(elem, base(t), args[0].span)
                self.move_if_needed(args[0])
                return "()"
            if name == "len":
                self._arity(0, args, e, "method `len`")
                e.call_kind = "builtin"
                return "i64"
            if name == "is_empty":
                self._arity(0, args, e, "method `is_empty`")
                e.call_kind = "builtin"
                return "bool"
            if name == "pop":
                self._arity(0, args, e, "method `pop`")
                self.require_mut_borrow(recv)
                return f"Option<{elem}>"
            if name == "clear":
                self._arity(0, args, e, "method `clear`")
                self.require_mut_borrow(recv)
                e.call_kind = "builtin"
                return "()"
            if name == "clone":
                self._arity(0, args, e, "method `clone`")
                e.call_kind = "builtin"
                return rt
            if name == "iter":
                self._arity(0, args, e, "method `iter`")
                e.call_kind = "builtin"
                return f"Iter<{elem}>"
            self.no_method(name, rt, e.span)

        if (rt.startswith("Iter<") and rt.endswith(">")) or rt == "Chars":
            elem = rt[5:-1] if rt.startswith("Iter<") else "char"
            adapted = self._check_adapter(e, elem)
            if adapted is not None:
                return adapted

        if rt in ("String", "str"):
            if name == "len":
                self._arity(0, args, e, "method `len`")
                e.call_kind = "builtin"
                return "i64"
            if name == "is_empty":
                self._arity(0, args, e, "method `is_empty`")
                e.call_kind = "builtin"
                return "bool"
            if name == "to_string":
                self._arity(0, args, e, "method `to_string`")
                e.call_kind = "builtin"
                return "String"
            if name == "clone":
                self._arity(0, args, e, "method `clone`")
                e.call_kind = "builtin"
                return rt
            if name == "chars":
                self._arity(0, args, e, "method `chars`")
                e.call_kind = "builtin"
                return "Chars"
            if name == "push_str" and rt == "String":
                self._arity(1, args, e, "method `push_str`")
                self.require_mut_borrow(recv)
                t = base(self.check_expr(args[0]))
                if t not in ("str", "String"):
                    self.type_mismatch("&str", t, args[0].span)
                return "()"
            if name == "push" and rt == "String":
                self._arity(1, args, e, "method `push`")
                self.require_mut_borrow(recv)
                t = base(self.check_expr(args[0]))
                if t != "char":
                    self.type_mismatch("char", t, args[0].span)
                e.call_kind = "str_push"
                return "()"
            if name == "trim":
                self._arity(0, args, e, "method `trim`")
                e.call_kind = "builtin"
                return "str"
            if name in ("to_uppercase", "to_lowercase"):
                self._arity(0, args, e, f"method `{name}`")
                e.call_kind = "builtin"
                return "String"
            if name in ("contains", "starts_with", "ends_with"):
                self._arity(1, args, e, f"method `{name}`")
                t = base(self.check_expr(args[0]))
                if t not in ("str", "String", "char"):
                    self.type_mismatch("&str", t, args[0].span)
                e.call_kind = "builtin"
                return "bool"
            if name == "split":
                self._arity(1, args, e, "method `split`")
                t = base(self.check_expr(args[0]))
                if t not in ("str", "String", "char"):
                    self.type_mismatch("&str", t, args[0].span)
                e.call_kind = "builtin"
                return "Vec<str>"
            if name == "replace":
                self._arity(2, args, e, "method `replace`")
                t0 = base(self.check_expr(args[0]))
                if t0 not in ("str", "String", "char"):
                    self.type_mismatch("&str", t0, args[0].span)
                t1 = base(self.check_expr(args[1]))
                if t1 not in ("str", "String"):
                    self.type_mismatch("&str", t1, args[1].span)
                e.call_kind = "builtin"
                return "String"
            if name == "parse":
                self._arity(0, args, e, "method `parse`")
                e.call_kind = "builtin"
                return "Result<i64, String>"
            self.no_method(name, rt, e.span)

        if rt == "char":
            if name == "to_string":
                self._arity(0, args, e, "method `to_string`")
                e.call_kind = "builtin"
                return "String"
            if name == "clone":
                self._arity(0, args, e, "method `clone`")
                e.call_kind = "builtin"
                return "char"
            self.no_method(name, rt, e.span)

        if rt in ("i64", "f64", "bool"):
            if name == "to_string":
                self._arity(0, args, e, "method `to_string`")
                e.call_kind = "builtin"
                return "String"
            if name == "clone":
                self._arity(0, args, e, "method `clone`")
                e.call_kind = "builtin"
                return rt
            self.no_method(name, rt, e.span)

        if rt.startswith("Option<") and rt.endswith(">"):
            inner = rt[7:-1]
            if name == "unwrap":
                self._arity(0, args, e, "method `unwrap`")
                return inner
            if name == "unwrap_or":
                self._arity(1, args, e, "method `unwrap_or`")
                t = self.check_expr(args[0])
                if not compat(inner, t):
                    self.type_mismatch(inner, base(t), args[0].span)
                self.move_if_needed(args[0])
                return inner
            if name in ("is_some", "is_none"):
                self._arity(0, args, e, f"method `{name}`")
                e.call_kind = "builtin"
                return "bool"
            if name == "clone":
                self._arity(0, args, e, "method `clone`")
                e.call_kind = "builtin"
                return rt
            self.no_method(name, rt, e.span)

        if rt.startswith("Result<") and rt.endswith(">"):
            parts = split_args(rt[7:-1])
            ok_t = parts[0] if parts else "?"
            if name == "unwrap":
                self._arity(0, args, e, "method `unwrap`")
                return ok_t
            if name == "unwrap_or":
                self._arity(1, args, e, "method `unwrap_or`")
                t = self.check_expr(args[0])
                if not compat(ok_t, t):
                    self.type_mismatch(ok_t, base(t), args[0].span)
                self.move_if_needed(args[0])
                return ok_t
            if name in ("is_ok", "is_err"):
                self._arity(0, args, e, f"method `{name}`")
                e.call_kind = "builtin"
                return "bool"
            if name == "clone":
                self._arity(0, args, e, "method `clone`")
                e.call_kind = "builtin"
                return rt
            self.no_method(name, rt, e.span)

        self.no_method(name, rt, e.span)

    def _check_closure(self, e, hint=None, params=None):
        """Check a closure literal. Parameter types come from the annotation,
        from an expected function type (`hint`), or from an adapter's element
        type (`params`). Returns the closure's `fn(...)->...` type."""
        expected = params
        if expected is None and hint is not None and is_fn_type(hint):
            expected = fn_type_parts(hint)[0]
        if expected is not None and len(e.params) != len(expected):
            n = len(expected)
            raise CompileError(
                f"closure is expected to take {n} argument{'s' if n != 1 else ''}, "
                f"but it takes {len(e.params)}",
                code="E0593", span=e.span,
                labels=[Label(e.span, f"expected a closure that takes {n} argument{'s' if n != 1 else ''}", True)])
        ptys = []
        for i, p in enumerate(e.params):
            pty = p.ty
            if pty is None and expected is not None:
                cand = expected[i]
                if cand and not unknown(cand):
                    pty = cand
            if pty is None or unknown(pty):
                shown = p.name if p.name else "_"
                raise CompileError(
                    "type annotations needed", code="E0282", span=p.span,
                    labels=[Label(p.span, "cannot infer type", True)],
                    help=f"consider giving this closure parameter an explicit type: `|{shown}: i64|`")
            ptys.append(pty)
        marker = len(self.borrows)
        outer = {id(v) for scope in self.scopes for v in scope.values()}
        self.closure_outer.append(outer)
        self.scopes.append({})
        try:
            for p, pty in zip(e.params, ptys):
                if p.pat is not None:
                    self._check_pattern(p.pat, pty)
                else:
                    self.scopes[-1][p.name] = Var(pty, False)
            if isinstance(e.body, A.BlockExpr):
                rt = self.check_block(e.body.block)
            else:
                rt = self.check_expr(e.body)
        finally:
            self.scopes.pop()
            self.closure_outer.pop()
            del self.borrows[marker:]
        e.param_types = ptys
        e.ret_ty = rt
        return f"fn({','.join(ptys)})->{rt}"

    def _check_adapter(self, e, elem):
        """Eager iterator adapters on `Iter<T>` / `Chars`. Returns the result
        type, or None when `e.name` is not an adapter."""
        name, args = e.name, e.args
        it_t = f"Iter<{elem}>"

        def closure_arg(what):
            self._arity(1, args, e, f"method `{what}`")
            cl = args[0]
            if not isinstance(cl, A.Closure):
                t = base(self.check_expr(cl))
                raise CompileError(
                    f"the method `{what}` expects a closure here, found `{t}`",
                    code="E0277", span=cl.span,
                    labels=[Label(cl.span, f"`{t}` is not a closure", True)],
                    help="write a closure like `|x| x * 2`")
            t = self._check_closure(cl, params=[elem])
            cl.ty = t
            return cl, fn_type_parts(t)[1]

        if name == "map":
            cl, ret = closure_arg("map")
            e.call_kind = "builtin"
            return f"Iter<{ret}>"
        if name == "filter":
            cl, ret = closure_arg("filter")
            if ret != "bool":
                self.type_mismatch("bool", base(ret), cl.body.span)
            e.call_kind = "builtin"
            return it_t
        if name == "enumerate":
            self._arity(0, args, e, "method `enumerate`")
            e.call_kind = "builtin"
            return f"Iter<(i64,{elem})>"
        if name == "sum":
            self._arity(0, args, e, "method `sum`")
            if elem not in ("i64", "f64"):
                raise CompileError(
                    f"the trait `Sum` is not implemented for `{elem}`",
                    code="E0277", span=e.span,
                    labels=[Label(e.span, f"`{elem}` values cannot be summed in this toy", True)])
            e.call_kind = "builtin"
            return elem
        if name == "collect":
            self._arity(0, args, e, "method `collect`")
            e.call_kind = "builtin"
            return f"Vec<{elem}>"
        if name == "count":
            self._arity(0, args, e, "method `count`")
            e.call_kind = "builtin"
            return "i64"
        if name in ("take", "skip"):
            self._arity(1, args, e, f"method `{name}`")
            n = base(self.check_expr(args[0]))
            if n != "i64":
                self.type_mismatch("i64", n, args[0].span)
            e.call_kind = "builtin"
            return it_t
        if name == "rev":
            self._arity(0, args, e, "method `rev`")
            e.call_kind = "builtin"
            return it_t
        return None

    def _struct_subst(self, name, type_str):
        """Map a generic struct's declared type params to the args in `type_str`."""
        decl_tps = self.struct_tparams.get(name) or []
        if not decl_tps:
            return {}
        args = type_head(base(type_str))[1] or ["?" for _ in decl_tps]
        if len(args) != len(decl_tps):
            return {}
        return {tp.name: a for tp, a in zip(decl_tps, args)}

    def _check_field(self, e):
        rt = base(self.check_expr(e.recv))
        head, _args = type_head(rt)
        fields = self.structs.get(head)
        if fields is None:
            raise CompileError(
                f"no field `{e.name}` on type `{rt}`", code="E0609", span=e.span)
        subst = self._struct_subst(head, rt)
        for fname, fty in fields:
            if fname == e.name:
                return subst_type(fty, subst)
        avail = ", ".join(f"`{f}`" for f, _ in fields)
        raise CompileError(
            f"no field `{e.name}` on type `{rt}`", code="E0609", span=e.span,
            note=f"available fields: {avail}" if avail else None)

    def _check_index(self, e):
        rt = base(self.check_expr(e.recv))
        if isinstance(e.index, A.Range):
            rng = e.index
            if rng.start is not None:
                st = base(self.check_expr(rng.start))
                if st != "i64":
                    self.type_mismatch("i64", st, rng.start.span)
            if rng.end is not None:
                et = base(self.check_expr(rng.end))
                if et != "i64":
                    self.type_mismatch("i64", et, rng.end.span)
            if rt.startswith("Vec<") and rt.endswith(">"):
                e.slice_kind = "vec"
                return rt
            if rt in ("str", "String"):
                e.slice_kind = "str"
                return "str"
            raise CompileError(
                f"cannot slice a value of type `{rt}` in this toy (only `Vec<T>` and strings can be sliced)",
                code="E0277", span=e.span,
                labels=[Label(e.span, f"`{rt}` cannot be sliced", True)])
        it = base(self.check_expr(e.index))
        if not (rt.startswith("Vec<") and rt.endswith(">")):
            raise CompileError(
                f"type `{rt}` cannot be indexed (only `Vec<T>` supports indexing in this toy)",
                span=e.span)
        if it != "i64":
            self.type_mismatch("i64", it, e.index.span)
        return rt[4:-1]

    def _check_macro(self, e):
        marker = len(self.borrows)
        try:
            return self._check_macro_inner(e)
        finally:
            del self.borrows[marker:]

    def _check_macro_inner(self, e):
        name = e.name
        if name in ("assert", "assert_eq"):
            offset = 1 if name == "assert" else 2
            if name == "assert":
                ct = base(self.check_expr(e.args[0]))
                if ct != "bool":
                    self.type_mismatch("bool", ct, e.args[0].span)
            else:
                lt = base(self.check_expr(e.args[0]))
                rt = base(self.check_expr(e.args[1]))
                if not (compat(lt, rt) or compat(rt, lt)):
                    self.type_mismatch(lt, rt, e.args[1].span)
            fmt_args = e.args[offset:]
            if e.fmt is not None:
                try:
                    parts = parse_format(e.fmt)
                except ValueError as ex:
                    raise CompileError(str(ex), span=e.span)
                slots = sum(1 for p in parts if p[0] == "slot" and p[1] == "")
                if slots != len(fmt_args):
                    was = "was" if len(fmt_args) == 1 else "were"
                    raise CompileError(
                        f"{slots} positional argument{'s' if slots != 1 else ''} in format string, "
                        f"but there {was} {len(fmt_args)} argument{'s' if len(fmt_args) != 1 else ''}",
                        span=e.span)
                for p in parts:
                    if p[0] == "slot" and p[1]:
                        cname = p[1]
                        var = self.lookup(cname)
                        if var is None:
                            raise CompileError(
                                f"cannot find value `{cname}` in this scope", code="E0425", span=e.span,
                                labels=[Label(e.span, "not found in this scope", True)])
                        if var.moved and not self.unsafe_depth:
                            self.moved_use_error(cname, var, e.span)
                for a in fmt_args:
                    self.check_expr(a)
            return "()"
        if name in ("println", "print", "format", "panic", "unreachable"):
            fmt = e.fmt or ""
            for a in e.args:
                self.check_expr(a)      # no moves: formatting borrows its args
            try:
                parts = parse_format(fmt)
            except ValueError as ex:
                raise CompileError(str(ex), span=e.span)
            slots = sum(1 for p in parts if p[0] == "slot" and p[1] == "")
            captures = [p[1] for p in parts if p[0] == "slot" and p[1]]
            if slots != len(e.args):
                was = "was" if len(e.args) == 1 else "were"
                raise CompileError(
                    f"{slots} positional argument{'s' if slots != 1 else ''} in format string, "
                    f"but there {was} {len(e.args)} argument{'s' if len(e.args) != 1 else ''}",
                    span=e.span)
            for cname in captures:
                var = self.lookup(cname)
                if var is None:
                    raise CompileError(
                        f"cannot find value `{cname}` in this scope", code="E0425", span=e.span,
                        labels=[Label(e.span, "not found in this scope", True)],
                        help=f"inline format captures only see local variables; declare `{cname}` or pass it as an argument")
                if var.moved and not self.unsafe_depth:
                    self.moved_use_error(cname, var, e.span)
            if name == "format":
                return "String"
            if name in ("panic", "unreachable"):
                return "!"
            return "()"
        if name == "vec":
            if e.repeat:
                if len(e.args) != 2:
                    raise CompileError("malformed `vec![value; count]`", span=e.span)
                vt = self.check_expr(e.args[0])
                self.move_if_needed(e.args[0])
                nt = base(self.check_expr(e.args[1]))
                if nt != "i64":
                    self.type_mismatch("i64", nt, e.args[1].span)
                return f"Vec<{vt}>"
            if not e.args:
                return "Vec<?>"
            ts = [self.check_expr(a) for a in e.args]
            first = ts[0]
            for a, t in zip(e.args[1:], ts[1:]):
                if not compat(first, t):
                    self.type_mismatch(first, base(t), a.span)
            for a in e.args:
                self.move_if_needed(a)
            return f"Vec<{first}>"
        raise CompileError(f"cannot find macro `{name}!` in this scope", span=e.span)

    def _check_struct_lit(self, e, hint=None):
        fields_def = self.structs.get(e.name)
        if fields_def is None:
            raise CompileError(
                f"cannot find struct, variant or union type `{e.name}` in this scope",
                code="E0422", span=e.span)
        defmap = dict(fields_def)
        decl_tps = self.struct_tparams.get(e.name) or []
        tnames = [tp.name for tp in decl_tps]
        tmap = {}
        if decl_tps and hint is not None:
            hh, hargs = type_head(base(hint))
            if hh == e.name and hargs is not None and len(hargs) == len(tnames):
                for n, a in zip(tnames, hargs):
                    self.unify(n, a, tmap, tnames, e.span)
        seen = {}
        for fname, fexpr in e.fields:
            if fname not in defmap:
                raise CompileError(
                    f"struct `{e.name}` has no field named `{fname}`",
                    code="E0560", span=getattr(fexpr, "span", e.span))
            if fname in seen:
                raise CompileError(
                    f"field `{fname}` specified more than once", code="E0062", span=fexpr.span)
            expected = subst_type(defmap[fname], tmap)
            hint_f = expected if not mentions_typevar(expected, tnames) else None
            t = self.check_expr(fexpr, hint=hint_f)
            self.unify(defmap[fname], t, tmap, tnames, fexpr.span)
            self.move_if_needed(fexpr)
            seen[fname] = t
        missing = [f for f, _ in fields_def if f not in seen]
        if missing:
            names = ", ".join(f"`{m}`" for m in missing)
            raise CompileError(
                f"missing field{'s' if len(missing) != 1 else ''} {names} in initializer of `{e.name}`",
                code="E0063", span=e.span,
                labels=[Label(e.span, f"missing field{'s' if len(missing) != 1 else ''} {names}", True)])
        if tnames:
            unresolved = [n for n in tnames if n not in tmap]
            if unresolved:
                unames = ", ".join(f"`{n}`" for n in unresolved)
                raise CompileError(
                    "type annotations needed", code="E0282", span=e.span,
                    labels=[Label(e.span, f"cannot infer type parameter {unames}", True)],
                    help=f"this toy has no turbofish; annotate the binding, e.g. `let x: {e.name}<i64> = ...`")
            self.check_tp_bounds(decl_tps, tmap, e.span)
            return e.name + "<" + ",".join(subst_type(n, tmap) for n in tnames) + ">"
        return e.name

    def _join_branches(self, kind, then_t, then_span, els_t, els_span, e):
        """Join the types of the two branches of an if / if let / match."""
        if then_t == "!" and els_t == "!":
            return "!"
        if then_t == "!":
            return els_t
        if els_t == "!":
            return then_t
        if then_t == "()" and els_t == "()":
            return "()"
        if then_t == "()" or els_t == "()":
            exp, found = (then_t, els_t) if then_t != "()" else (els_t, then_t)
            raise CompileError(
                f"`{kind}` and `else` have incompatible types", code="E0308",
                labels=[Label(then_span, f"expected `{base(exp)}`, found `{base(then_t)}`", False),
                        Label(els_span, f"expected `{base(exp)}`, found `{base(els_t)}`", False)],
                span=e.span)
        if compat(then_t, els_t):
            return then_t
        if compat(els_t, then_t):
            return els_t
        raise CompileError(
            f"`{kind}` and `else` have incompatible types", code="E0308", span=e.span,
            labels=[Label(then_span, f"expected `{base(then_t)}`, found `{base(els_t)}`", False)])

    def _check_if(self, e):
        ct = base(self.check_expr(e.cond))
        if ct != "bool":
            self.type_mismatch("bool", ct, e.cond.span)
        snap = self.snapshot_moved()
        then_t = self.check_block(e.then)
        then_snap = self.snapshot_moved()
        self.restore_moved(snap)
        if e.els is None:
            self.merge_moved(snap, then_snap, snap)
            if then_t not in ("()", "!"):
                raise CompileError(
                    "`if` may be missing an `else` clause", code="E0317", span=e.span,
                    labels=[Label(e.span, f"expected `()`, found `{base(then_t)}`", True),
                            Label(e.span, "`if` expressions without `else` evaluate to `()`", False)],
                    help="add an `else` clause, or turn the tail expression into a statement with `;`")
            return "()"
        els_t = self.check_block(e.els)
        els_snap = self.snapshot_moved()
        self.merge_moved(snap, then_snap, els_snap)
        return self._join_branches("if", then_t, e.then.span, els_t, e.els.span, e)

    def _check_if_let(self, e):
        vt = base(self.check_expr(e.value))
        if self._pat_moves(e.pattern):
            self.move_if_needed(e.value)
        snap = self.snapshot_moved()
        self.scopes.append({})
        try:
            self._check_pattern(e.pattern, vt)
            then_t = self.check_block(e.then)
        finally:
            self.scopes.pop()
        then_snap = self.snapshot_moved()
        self.restore_moved(snap)
        if e.els is None:
            self.merge_moved(snap, then_snap, snap)
            if then_t not in ("()", "!"):
                raise CompileError(
                    "`if let` may be missing an `else` clause", code="E0317", span=e.span,
                    labels=[Label(e.span, f"expected `()`, found `{base(then_t)}`", True),
                            Label(e.span, "`if let` expressions without `else` evaluate to `()`", False)],
                    help="add an `else` clause, or turn the tail expression into a statement with `;`")
            return "()"
        els_t = self.check_block(e.els)
        els_snap = self.snapshot_moved()
        self.merge_moved(snap, then_snap, els_snap)
        return self._join_branches("if let", then_t, e.then.span, els_t, e.els.span, e)

    def _check_try(self, e):
        t = base(self.check_expr(e.expr))
        ret = base(getattr(self, "cur_ret", None) or self.fn_info.ret) if self.fn_info is not None else "()"
        base_msg = ("the `?` operator can only be used in a function that returns "
                    "`Result` or `Option` (or another type that implements `FromResidual`)")
        if t.startswith("Option<") and t.endswith(">"):
            inner = t[7:-1]
            if not (ret.startswith("Option<") and ret.endswith(">")):
                raise CompileError(
                    base_msg, code="E0277", span=e.span,
                    labels=[Label(e.span,
                                  f"this function should return `Option` to accept `?`", True)],
                    note=f"the function returns `{ret}`")
            self.move_if_needed(e.expr)
            e.try_kind = "option"
            return inner
        if t.startswith("Result<") and t.endswith(">"):
            parts = split_args(t[7:-1])
            ok_t, err_t = (parts + ["?", "?"])[:2]
            if not (ret.startswith("Result<") and ret.endswith(">")):
                raise CompileError(
                    base_msg, code="E0277", span=e.span,
                    labels=[Label(e.span,
                                  f"this function should return `Result` to accept `?`", True)],
                    note=f"the function returns `{ret}`")
            rparts = split_args(ret[7:-1])
            ret_err = rparts[1] if len(rparts) > 1 else "?"
            if not (compat(ret_err, err_t) or compat(err_t, ret_err)):
                raise CompileError(
                    f"`?` couldn't convert the error to `{ret_err}`", code="E0277", span=e.span,
                    labels=[Label(e.span, f"the question mark operation (`?`) implicitly performs a conversion on the error value using the `From` trait", True)],
                    note=f"required because of the requirements on the impl of `From<{err_t}>` for `{ret_err}`",
                    help="this toy only allows `?` when the error types are compatible")
            self.move_if_needed(e.expr)
            e.try_kind = "result"
            return ok_t
        raise CompileError(
            "the `?` operator can only be applied to values that implement `Try`",
            code="E0277", span=e.span,
            labels=[Label(e.span, f"the `?` operator cannot be applied to type `{t}`", True)],
            note="this toy only supports `?` on `Option<T>` and `Result<T, E>`")

    def _check_tuple(self, e):
        if not e.items:
            return "()"
        ts = []
        for it in e.items:
            ts.append(self.check_expr(it))
            self.move_if_needed(it)
        return "(" + ",".join(ts) + ")"

    def _check_match(self, e):
        st = base(self.check_expr(e.scrut))
        st_head = type_head(st)[0]
        if st_head in self.enums:
            expected = set(self.enums[st_head].keys())
        elif st == "bool":
            expected = {"true", "false"}
        elif st.startswith("Option<"):
            expected = {"Some", "None"}
        elif st.startswith("Result<"):
            expected = {"Ok", "Err"}
        else:
            expected = None
        if isinstance(e.scrut, A.Ident) and any(self._pat_moves(a.pattern) for a in e.arms):
            self.move_if_needed(e.scrut)
        covered = set()
        has_wild = False
        arm_types = []
        for arm in e.arms:
            self.scopes.append({})
            try:
                refutable, keys = self._check_pattern(arm.pattern, st)
                if arm.guard is not None:
                    gt = base(self.check_expr(arm.guard))
                    if not compat("bool", gt):
                        self.type_mismatch("bool", gt, arm.guard.span)
                    # a guarded arm never counts towards exhaustiveness
                elif not refutable:
                    has_wild = True
                else:
                    covered.update(keys)
                t = self.check_block(arm.body)
                arm_types.append((t, arm.body.span))
            finally:
                self.scopes.pop()
        if not has_wild:
            if expected is None:
                raise CompileError(
                    f"non-exhaustive patterns: `_` not covered", code="E0004", span=e.span,
                    labels=[Label(e.span, "`_` not covered", True)],
                    note=f"the type `{st}` has more possible values than this toy can enumerate; add a `_` arm")
            missing = sorted(expected - covered)
            if missing:
                names = ", ".join(f"`{m}`" for m in missing)
                raise CompileError(
                    f"non-exhaustive patterns: {names} not covered", code="E0004",
                    span=e.span,
                    labels=[Label(e.span, f"`{missing[0]}` not covered", True)])
        live = [(t, sp) for t, sp in arm_types if t != "!"]
        if not live:
            return "!" if arm_types else "()"
        first = live[0][0]
        for t, sp in live[1:]:
            if not (compat(first, t) or compat(t, first)):
                raise CompileError(
                    "`match` arms have incompatible types", code="E0308", span=sp,
                    labels=[Label(sp, f"expected `{base(first)}`, found `{base(t)}`", True)])
        return first

    def _pat_moves(self, pat):
        """Does this pattern bind a value by move (so matching moves the scrutinee)?"""
        if isinstance(pat, A.PatIdent):
            return True
        if isinstance(pat, A.PatAt):
            return True
        if isinstance(pat, A.PatOr):
            return any(self._pat_moves(p) for p in pat.alts)
        if isinstance(pat, A.PatPath):
            return any(self._pat_moves(p) for p in pat.sub)
        if isinstance(pat, A.PatTuple):
            return any(self._pat_moves(p) for p in pat.items)
        return False

    def _check_pattern(self, pat, st):
        """Returns (refutable, coverage_keys). Binds variables into self.scopes[-1]."""
        if isinstance(pat, A.PatWild):
            return False, []
        if isinstance(pat, A.PatIdent):
            self.scopes[-1][pat.name] = Var(st, False)
            return False, []
        if isinstance(pat, A.PatAt):
            r, keys = self._check_pattern(pat.sub, st)
            self.scopes[-1][pat.name] = Var(st, False)
            return r, keys
        if isinstance(pat, A.PatTuple):
            bt = base(st)
            if not (bt.startswith("(") and bt.endswith(")")):
                self.type_mismatch("(..)", bt, pat.span)
            elems = tuple_elems(bt) if bt != "()" else []
            if len(elems) != len(pat.items):
                raise CompileError(
                    f"this pattern has {len(pat.items)} field{'s' if len(pat.items) != 1 else ''}, "
                    f"but the matching tuple has {len(elems)} field{'s' if len(elems) != 1 else ''}",
                    code="E0023", span=pat.span)
            refut = False
            keys = []
            for sub, et in zip(pat.items, elems):
                r, k = self._check_pattern(sub, et)
                refut = refut or r
                keys.extend(k)
            return refut, (keys if refut else [])
        if isinstance(pat, A.PatOr):
            results = []
            for alt in pat.alts:
                sub = {}
                self.scopes.append(sub)
                try:
                    r, k = self._check_pattern(alt, st)
                finally:
                    self.scopes.pop()
                results.append((r, k, sub))
            first = results[0][2]
            for r, k, sub in results[1:]:
                if set(sub) != set(first):
                    raise CompileError(
                        "all alternatives of an or-pattern must bind the same variables",
                        code="E0408", span=pat.span,
                        labels=[Label(pat.span, "variable bindings differ between alternatives", True)],
                        note=f"alternative binds {sorted(sub) or 'nothing'}, expected {sorted(first) or 'nothing'}")
                for n in sub:
                    if not (compat(first[n].type, sub[n].type) or compat(sub[n].type, first[n].type)):
                        self.type_mismatch(first[n].type, base(sub[n].type), pat.span)
            for n, v in first.items():
                self.scopes[-1][n] = Var(v.type, False)
            refut = all(r for r, _, _ in results)
            keys = []
            for _, k, _ in results:
                keys.extend(k)
            return refut, keys
        if isinstance(pat, A.PatLit):
            exp = {"int": "i64", "str": "str", "char": "char", "bool": "bool"}[pat.kind]
            if not compat(exp, st):
                self.type_mismatch(exp, base(st), pat.span)
            if pat.kind == "bool":
                return True, ["true" if pat.value else "false"]
            return True, [("lit", pat.kind, pat.value)]
        if isinstance(pat, A.PatPath):
            parts = pat.parts
            if parts == ["None"]:
                if not st.startswith("Option<"):
                    self.type_mismatch("Option<_>", base(st), pat.span)
                if pat.sub:
                    raise CompileError("`None` takes no fields", span=pat.span)
                return True, ["None"]
            if parts == ["Some"]:
                if not (st.startswith("Option<") and st.endswith(">")):
                    self.type_mismatch("Option<_>", base(st), pat.span)
                if len(pat.sub) != 1:
                    raise CompileError("`Some` takes 1 field", code="E0023", span=pat.span)
                self._check_pattern(pat.sub[0], st[7:-1])
                return True, ["Some"]
            if parts == ["Ok"]:
                if not (st.startswith("Result<") and st.endswith(">")):
                    self.type_mismatch("Result<_,_>", base(st), pat.span)
                if len(pat.sub) != 1:
                    raise CompileError("`Ok` takes 1 field", code="E0023", span=pat.span)
                self._check_pattern(pat.sub[0], split_args(st[7:-1])[0])
                return True, ["Ok"]
            if parts == ["Err"]:
                if not (st.startswith("Result<") and st.endswith(">")):
                    self.type_mismatch("Result<_,_>", base(st), pat.span)
                if len(pat.sub) != 1:
                    raise CompileError("`Err` takes 1 field", code="E0023", span=pat.span)
                self._check_pattern(pat.sub[0], split_args(st[7:-1])[1])
                return True, ["Err"]
            if len(parts) == 2 and parts[0] in self.enums:
                st_head, st_args = type_head(st)
                if st_head != parts[0]:
                    self.type_mismatch(st, parts[0], pat.span)
                variants = self.enums[parts[0]]
                vn = parts[1]
                if vn not in variants:
                    raise CompileError(
                        f"no variant named `{vn}` found for enum `{parts[0]}`", code="E0599", span=pat.span)
                fts = variants[vn]
                if fts is None:
                    if pat.sub:
                        raise CompileError(
                            f"variant `{parts[0]}::{vn}` has no fields", code="E0023", span=pat.span)
                    return True, [vn]
                if len(pat.sub) != len(fts):
                    raise CompileError(
                        f"this pattern has {len(pat.sub)} field{'s' if len(pat.sub) != 1 else ''}, "
                        f"but variant `{parts[0]}::{vn}` has {len(fts)} field{'s' if len(fts) != 1 else ''}",
                        code="E0023", span=pat.span)
                decl_tps = self.enum_tparams.get(parts[0]) or []
                subst = {}
                if decl_tps:
                    sargs = st_args if st_args is not None else ["?" for _ in decl_tps]
                    if len(sargs) == len(decl_tps):
                        subst = {tp.name: a for tp, a in zip(decl_tps, sargs)}
                for sub, ft in zip(pat.sub, fts):
                    self._check_pattern(sub, subst_type(ft, subst))
                return True, [vn]
            raise CompileError(
                f"cannot find path `{'::'.join(parts)}` in this scope", code="E0433", span=pat.span)
        raise CompileError(f"unsupported pattern: {type(pat).__name__}", span=getattr(pat, "span", None))

    def _check_assign(self, e):
        place, value = e.place, e.value
        if isinstance(place, A.Ident):
            var = self.lookup(place.name)
            if var is None:
                raise CompileError(
                    f"cannot find value `{place.name}` in this scope", code="E0425", span=place.span)
            if not var.mutable:
                raise CompileError(
                    f"cannot assign twice to immutable variable `{place.name}`",
                    code="E0384", span=place.span,
                    labels=[Label(place.span, "cannot assign twice to immutable variable", True)],
                    help=f"consider changing this to be mutable: `let mut {place.name} = ...`")
            if not self.unsafe_depth:
                for b in self.borrows:
                    if b.name == place.name:
                        raise CompileError(
                            f"cannot assign to `{place.name}` because it is borrowed",
                            code="E0506",
                            labels=[Label(b.span, f"borrow of `{place.name}` occurs here", False),
                                    Label(place.span, f"assignment to borrowed `{place.name}` occurs here", True)])
            prev_target = self.borrow_target
            self.borrow_target = place.name
            try:
                vt = self.check_expr(value)
            finally:
                self.borrow_target = prev_target
            if not compat(var.type, vt):
                self.type_mismatch(var.type, base(vt), value.span)
            self.move_if_needed(value)
            var.moved = False
            var.moved_at = None
            return "()"
        if isinstance(place, A.Field):
            rt = base(self.check_expr(place.recv))
            head, _args = type_head(rt)
            fields = self.structs.get(head)
            subst = self._struct_subst(head, rt)
            fty = None
            if fields is not None:
                for fn, ft in fields:
                    if fn == place.name:
                        fty = subst_type(ft, subst)
            if fty is None:
                raise CompileError(
                    f"no field `{place.name}` on type `{rt}`", code="E0609", span=place.span)
            root = place.recv
            while isinstance(root, A.Field):
                root = root.recv
            if isinstance(root, A.Ident):
                v = self.lookup(root.name)
                if v is not None and not v.mutable:
                    raise CompileError(
                        f"cannot assign to `{root.name}.{place.name}`, as `{root.name}` is not declared as mutable",
                        code="E0594", span=place.span,
                        labels=[Label(place.span, "cannot assign to this expression", True)],
                        help=f"consider changing this to be mutable: `let mut {root.name} = ...`")
            vt = self.check_expr(value)
            if not compat(fty, vt):
                self.type_mismatch(fty, base(vt), value.span)
            self.move_if_needed(value)
            return "()"
        if isinstance(place, A.Index):
            rt = base(self.check_expr(place.recv))
            it = base(self.check_expr(place.index))
            if not (rt.startswith("Vec<") and rt.endswith(">")):
                raise CompileError(
                    f"type `{rt}` cannot be indexed (only `Vec<T>` supports indexing in this toy)",
                    span=place.span)
            if it != "i64":
                self.type_mismatch("i64", it, place.index.span)
            root = place.recv
            if isinstance(root, A.Ident):
                v = self.lookup(root.name)
                if v is not None and not v.mutable:
                    raise CompileError(
                        f"cannot borrow `{root.name}` as mutable, as it is not declared as mutable",
                        code="E0596", span=place.span)
            elem = rt[4:-1]
            vt = self.check_expr(value)
            if not compat(elem, vt):
                self.type_mismatch(elem, base(vt), value.span)
            self.move_if_needed(value)
            return "()"
        raise CompileError("invalid left-hand side of an assignment", span=getattr(place, "span", None))
