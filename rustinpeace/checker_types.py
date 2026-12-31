"""Shared checker data model and pure type/format helpers.

Everything here is pure string-in/string-out (or a small record): no state,
no compiler context. `checker.py` re-exports these names so existing imports
(`from .checker import base, parse_format, trait_attr`) keep working.
"""
import builtins
import keyword
from dataclasses import dataclass, field
from typing import Optional

from . import types as _ir
from .formatting import count_placeholders, parse_format


def _format_compact(t: _ir.Type) -> str:
    """Format a structured `Type` IR node into RustInPeace's compact legacy string form.

    Matches existing checker/codegen conventions: no spaces after `,`/`;` or around `->`.
    """
    if isinstance(t, _ir.PrimType):
        return t.name
    if isinstance(t, _ir.UnitType):
        return "()"
    if isinstance(t, _ir.NeverType):
        return "!"
    if isinstance(t, _ir.UnknownType):
        return "?"
    if isinstance(t, _ir.WildcardType):
        return "_"
    if isinstance(t, _ir.InferVar):
        return f"?{t.id}"
    if isinstance(t, _ir.ParamType):
        return t.name
    if isinstance(t, _ir.RefType):
        return ("&mut " if t.mut else "&") + _format_compact(t.inner)
    if isinstance(t, _ir.TupleType):
        return _ir.compact_tuple(_format_compact(e) for e in t.elems)
    if isinstance(t, (_ir.ArrayType, _ir.PendingArrayType)):
        return f"[{_format_compact(t.elem)};{t.length}]"
    if isinstance(t, _ir.SliceType):
        return f"[{_format_compact(t.elem)}]"
    if isinstance(t, _ir.NamedType):
        if not t.args:
            return t.name
        return f"{t.name}<{','.join(_format_compact(a) for a in t.args)}>"
    if isinstance(t, _ir.AssocType):
        if t.trait is not None:
            return f"<{_format_compact(t.base)} as {t.trait}>::{t.name}"
        return f"{_format_compact(t.base)}::{t.name}"
    if isinstance(t, _ir.FnType):
        return (
            "fn(" + ",".join(_format_compact(p) for p in t.params)
            + ")->" + _format_compact(t.ret)
        )
    return _ir.format_type(t)


def _strip_all_refs(t: str) -> str:
    """Strip all outer `&` / `&mut ` layers, delegating to `types.strip_refs`."""
    if not _ir.is_ref(t):
        return t
    try:
        return _format_compact(_ir.strip_refs(_ir.parse_type(t)))
    except ValueError:
        cur = t
        while _ir.is_ref(cur):
            cur = _ir.strip_ref_once(cur)
        return cur


INT_PRIMS = _ir.INT_PRIMS
FLOAT_PRIMS = _ir.FLOAT_PRIMS
NUMERIC_PRIMS = INT_PRIMS | FLOAT_PRIMS

_INT_SPECS = {
    "i8": (8, True), "i16": (16, True), "i32": (32, True),
    "i64": (64, True), "i128": (128, True), "isize": (64, True),
    "u8": (8, False), "u16": (16, False), "u32": (32, False),
    "u64": (64, False), "u128": (128, False), "usize": (64, False),
}


def is_int(t):
    """True if `t` is an exact integer primitive name (does NOT strip `&`)."""
    return t in INT_PRIMS


def is_float(t):
    """True if `t` is an exact float primitive name (`f32` or `f64`)."""
    return t in FLOAT_PRIMS


def is_numeric(t):
    """True if `t` is an exact integer or float primitive name."""
    return t in NUMERIC_PRIMS


def int_spec(t):
    """Return `(bits, signed)` for integer primitive `t`, else `None`."""
    return _INT_SPECS.get(t)


COPY_PRIMS = tuple(sorted(NUMERIC_PRIMS)) + ("bool", "char", "str", "()")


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
    return _ir.strip_ref_once(t)


def split_args(s):
    out, depth, cur = [], 0, []
    for i, ch in enumerate(s):
        if ch in "<([":
            depth += 1
        elif ch in ">)]" and not (ch == ">" and i and s[i-1] == "-"):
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


def _parsed(t):
    """At the checker boundary, opaque recovery types have no child types."""
    try:
        return _ir.parse_type(t)
    except ValueError:
        return None


def tuple_elems(t):
    node = _parsed(t) if is_tuple(t) else None
    return [_format_compact(x) for x in node.elems] if isinstance(node, _ir.TupleType) else []


def array_parts(t):
    node = _parsed(t) if t.startswith("[") else None
    if isinstance(node, _ir.ArrayType):
        return _format_compact(node.elem), node.length
    return None


def slice_elem(t):
    node = _parsed(t) if t.startswith("[") else None
    return _format_compact(node.elem) if isinstance(node, _ir.SliceType) else None


def is_array(t):
    return array_parts(t) is not None


def is_copy(t):
    if _ir.is_ref(t):
        return not _ir.is_mut_ref(t)
    if t in COPY_PRIMS:
        return True
    if is_fn_type(t):
        return True
    if is_tuple(t):
        return all(is_copy(x) for x in tuple_elems(t))
    ap = array_parts(t)
    if ap is not None:
        return is_copy(ap[0])
    opt_inner = _ir.unwrap_generic(t, "Option")
    if opt_inner is not None:
        return is_copy(opt_inner)
    res_args = _ir.unwrap_generic_args(t, "Result")
    if res_args is not None:
        return all(is_copy(x) for x in res_args)
    return False


def is_fn_type(t):
    return t.startswith("fn(")


def is_fn_bound(b: str) -> bool:
    """True for the closure trait bounds `Fn(..)`, `FnMut(..)`, `FnOnce(..)`."""
    return b.startswith(("Fn(", "FnMut(", "FnOnce("))


def fn_bound_type(b: str) -> str:
    """Convert a closure bound string to a `fn(args)->ret` type string."""
    return "fn" + b[b.index("("):]


def fn_type_parts(t):
    node = _parsed(t) if is_fn_type(t) else None
    if isinstance(node, _ir.FnType):
        return [_format_compact(p) for p in node.params], _format_compact(node.ret)
    return None


def type_head(t):
    """Return the outer nominal type and its argument list, if applied."""
    node = _parsed(t) if "<" in t and t.endswith(">") else None
    if isinstance(node, _ir.NamedType) and node.args:
        return node.name, [_format_compact(a) for a in node.args]
    return t, None


def subst_type(t, mapping):
    """Instantiate type parameters simultaneously, including projection bases."""
    if not mapping or not t:
        return t
    if t in mapping:
        return mapping[t]
    try:
        parsed = _ir.parse_type(t, type_params=mapping)
        args = {k: _ir.parse_type(v) for k, v in mapping.items()}
    except ValueError:
        return t
    result = _ir.subst_type_params(parsed, args)
    return t if result is parsed else _format_compact(result)


def subst_assoc(t, assoc_map):
    """Substitute `Self::Assoc` references in a type string using `assoc_map`.

    Delegates to `rustinpeace.types.subst_assoc` so substitution is structural
    and free of prefix collisions.
    """
    if not assoc_map or "::" not in t:
        return t
    try:
        roots = {key.split("::", 1)[0] for key in assoc_map if "::" in key}
        parsed = _ir.parse_type(t, type_params=roots)
        ir_map = {k: _ir.parse_type(v) if isinstance(v, str) else v
                  for k, v in assoc_map.items()}
    except ValueError:
        return t
    res = _ir.subst_assoc(parsed, ir_map)
    return t if res is parsed else _format_compact(res)


def mentions_typevar(t, names):
    """Only a variable or projection base can mention a generic parameter."""
    if not names:
        return False
    try:
        parsed = _ir.parse_type(t, type_params=names)
    except ValueError:
        return False
    return any(isinstance(node, _ir.ParamType) for node in _ir.walk(parsed))


BUILTIN_BOUNDS = ("Copy", "Clone", "PartialOrd", "Ord", "Eq", "PartialEq", "Display")


STANDARD_TYPES = {
    "std::borrow::Cow": "Cow",
    "std::iter::Peekable": "Peekable", "std::iter::Fuse": "Fuse",
    "std::vec::Vec": "Vec", "std::string::String": "String",
    "std::fmt::Formatter": "Formatter", "std::fmt::Error": "fmt::Error",
    "std::fmt::Result": "Result<(),fmt::Error>",
    "std::option::Option": "Option", "std::result::Result": "Result",
    "std::boxed::Box": "Box", "std::collections::HashMap": "HashMap",
    "std::collections::VecDeque": "VecDeque", "std::collections::vec_deque::VecDeque": "VecDeque",
    "std::collections::BTreeMap": "BTreeMap", "std::collections::HashSet": "HashSet",
}


def _normalize_node(node):
    node = _ir.map_children(node, _normalize_node)
    if not isinstance(node, _ir.NamedType):
        return node
    name, args = node.name, node.args
    if name in ("std::str::Bytes", "str::Bytes") and not args:
        return _ir.NamedType("Iter", (_ir.NamedType("u8"),))
    if name in ("io::Result", "std::io::Result") and len(args) == 1:
        return _ir.NamedType("Result", (*args, _ir.NamedType("io::Error")))
    if name in ("vec::IntoIter", "std::vec::IntoIter", "IntoIter") and len(args) == 1:
        return _ir.NamedType("Iter", args)
    if name in ("iter::Once", "std::iter::Once") and len(args) == 1:
        return _ir.NamedType("Once", args)
    if name == "std::io::Error":
        return _ir.NamedType("io::Error", args)
    if name in ("std::fmt::Result", "fmt::Result") and not args:
        return _ir.NamedType("Result", (_ir.UNIT, _ir.NamedType("fmt::Error")))
    if name == "fmt::Formatter":
        return _ir.NamedType("Formatter", args)
    if name in STANDARD_TYPES:
        return _ir.NamedType(STANDARD_TYPES[name], args)
    return node


def normalize_type_alias(t):
    """Canonicalize std names and result aliases even inside container types."""
    if "::" not in t and "IntoIter<" not in t:
        return t
    node = _parsed(t)
    if node is None:
        return t
    result = _normalize_node(node)
    return _format_compact(result) if result is not node else t


_HASH_PRIMS = frozenset({
    "i8", "i16", "i32", "i64", "i128", "isize",
    "u8", "u16", "u32", "u64", "u128", "usize",
    "bool", "char", "str", "String",
})
_DISPLAY_PRIMS = _HASH_PRIMS | frozenset({"f32", "f64", "io::Error"})


def satisfies_builtin_trait(trait_name, t):
    """Return True if `t` satisfies a built-in `Hash` or `Display` bound."""
    cur = normalize_type_alias(_strip_all_refs(t))
    if cur in ("?", "_") or is_infer_var(cur):
        return True
    if is_tuple(cur):
        return all(satisfies_builtin_trait(trait_name, e) for e in tuple_elems(cur))
    if trait_name == "Hash":
        return cur in _HASH_PRIMS
    if trait_name == "Display":
        return cur in _DISPLAY_PRIMS
    return False


def _compatible(e, a):
    # Preserve the checker's existing auto-deref and string coercions.
    # More restrictive contexts check borrowing and value shape separately.
    e, a = _ir.strip_refs(e), _ir.strip_refs(a)
    holes = (_ir.UnknownType, _ir.WildcardType, _ir.InferVar)
    if e == a or isinstance(e, holes) or isinstance(a, holes) or a == _ir.NEVER:
        return True
    if isinstance(e, _ir.FnType) or isinstance(a, _ir.FnType):
        # Argument coercions at a call site do not change a pointer's ABI.
        return _ir.InferCtx(coerce_never=False).unify(e, a)[0]
    if e in _STRINGS and a in _STRINGS:
        return True
    if isinstance(e, _ir.SliceType):
        if isinstance(a, (_ir.ArrayType, _ir.SliceType)):
            return _compatible(e.elem, a.elem)
        if isinstance(a, _ir.NamedType) and a.name == "Vec" and len(a.args) == 1:
            return _compatible(e.elem, a.args[0])
        return e.elem in (_ir.PrimType("char"), _ir.PrimType("str")) and a in _STRINGS
    return (_ir.same_constructor(e, a)
            and all(_compatible(x, y) for x, y in zip(_ir.children(e), _ir.children(a))))


_STRINGS = (_ir.PrimType("str"), _ir.NamedType("String"))


def compat(expected, actual):
    """Directional structural compatibility, distinct from exact unification."""
    if expected == actual or actual in ("?", "_", "!") or expected in ("?", "_"):
        return True
    e = _parsed(normalize_type_alias(_strip_all_refs(expected)))
    a = _parsed(normalize_type_alias(_strip_all_refs(actual)))
    return e is not None and a is not None and _compatible(e, a)


def unknown(t):
    if "?" not in t and "_" not in t:
        return False
    try:
        return _ir.contains_unknown(_ir.parse_type(t))
    except ValueError:
        return "?" in t


def infer_slots(t):
    """Return the named holes that a later constraint can solve."""
    node = _parsed(t) if t and "?" in t else None
    return {f"?{slot}" for slot in _ir.free_infer_vars(node)} if node else set()


def is_infer_var(t):
    if len(t) < 2 or t[0] != "?" or not t[1:].isdigit():
        return False
    try:
        return isinstance(_ir.parse_type(t), _ir.InferVar)
    except ValueError:
        return False


class InferCtx:
    """Per-function local type-variable unification context (string facade).

    Backed by `rustinpeace.types.InferCtx` for structural unification, occurs
    check, and cycle-safe resolution while preserving the legacy string API.
    """

    def __init__(self, *, coerce_never: bool = True):
        self._inner = _ir.InferCtx(coerce_never=coerce_never)
        self.pending_calls = []  # (call node, bounds) awaiting later constraints
        self.projections = []  # associated outputs waiting for a receiver type

    @property
    def binding_count(self):
        return self._inner.binding_count

    def fresh(self) -> str:
        return _format_compact(self._inner.fresh())

    def resolve(self, t: str) -> str:
        if not self._inner._bindings or "?" not in t:
            return t
        try:
            parsed = _ir.parse_type(t)
        except ValueError:
            return t
        resolved = self._inner.resolve(parsed)
        return t if resolved is parsed else _format_compact(resolved)

    def join(self, a: str, b: str) -> Optional[str]:
        """Combine information from both branches, including anonymous holes."""
        if a == b:
            return a
        try:
            left = _ir.parse_type(a)
            right = _ir.parse_type(b)
        except ValueError:
            return None
        ok, result = self._inner.unify(left, right)
        return _format_compact(self._inner.resolve(result)) if ok else None

    def unify(self, a: str, b: str, *, coerce_never=None) -> bool:
        """Record a constraint `a == b`, binding inference variables when possible."""
        if a == b:
            return True
        try:
            ta = _ir.parse_type(a)
            tb = _ir.parse_type(b)
        except ValueError:
            return a == "?" or b == "?"
        ok, _ = self._inner.unify(ta, tb, coerce_never=coerce_never)
        return ok


def norm_unknown(t, hint):
    if unknown(t) and hint and not unknown(hint) and compat(hint, t):
        return hint
    return t


# ------------------------------------------------------------------ records

@dataclass
class Var:
    type: str
    mutable: bool = False
    moved: bool = False
    moved_at: object = None
    span: object = None
    used: bool = False
    mut_used: bool = False
    initialized: bool = True
    assigned: bool = True
    partial: dict = field(default_factory=dict)  # field path -> move span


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
    span: object = None
    allows: list = None
    is_const: bool = False
    module: tuple = ()
    visibility: str = "pub"
    impl_param_count: int = 0  # prefix of tparams supplied by the receiver


@dataclass
class Borrow:
    name: str
    kind: str                 # 'shared' | 'mut' | 'reserved' (two-phase method borrow)
    depth: int
    span: object
    holder: Optional[str] = None   # reference variable that carries this borrow, if any
    owner_id: Optional[int] = None  # a shadowed binding is a different place
    path: tuple = ()
    holder_id: Optional[int] = None
    through_ref: bool = False
    region: Optional[str] = None  # a reference supplied by the caller
    region_depth: int = 0
    temporary: bool = False
    extended: bool = False
    holder_path: tuple = ()  # field within the holder, distinct from the owner's path
    owner_depth: Optional[int] = None  # independent of holder's scope; zero for a reborrow
    until_drop: bool = False  # a guard's destructor still needs the borrowed place
