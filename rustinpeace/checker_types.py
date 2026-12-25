"""Shared checker data model and pure type/format helpers.

Everything here is pure string-in/string-out (or a small record): no state,
no compiler context. `checker.py` re-exports these names so existing imports
(`from .checker import base, parse_format, trait_attr`) keep working.
"""
import builtins
import keyword
from dataclasses import dataclass
from typing import Optional

from . import types as _ir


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
        if not t.elems:
            return "()"
        if len(t.elems) == 1:
            return f"({_format_compact(t.elems[0])},)"
        return "(" + ",".join(_format_compact(e) for e in t.elems) + ")"
    if isinstance(t, _ir.ArrayType):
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


def array_parts(t):
    """`[i64;3]` -> ('i64', 3); None if `t` is not an array type."""
    if not (t.startswith("[") and t.endswith("]") and ";" in t):
        return None
    inner = t[1:-1]
    # split at the top-level `;` (element type may contain `[T;N]` or tuples)
    depth = 0
    for i, ch in enumerate(inner):
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        elif ch == ";" and depth == 0:
            elem = inner[:i].strip()
            n = inner[i + 1:].strip()
            if n.isdigit():
                return elem, int(n)
            return None
    return None


def slice_elem(t):
    """`[i64]` -> 'i64'; None if `t` is not an unsized slice type."""
    if not (t.startswith("[") and t.endswith("]")):
        return None
    inner = t[1:-1]
    depth = 0
    for ch in inner:
        if ch in "<([":
            depth += 1
        elif ch in ">)]":
            depth -= 1
        elif ch == ";" and depth == 0:
            return None
    return inner.strip()


def is_array(t):
    return array_parts(t) is not None


def is_copy(t):
    if _ir.is_ref(t):
        return True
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
    if _ir.is_mut_ref(t):
        return "&mut " + subst_type(_ir.strip_ref_once(t), mapping)
    if _ir.is_ref(t):
        return "&" + subst_type(_ir.strip_ref_once(t), mapping)
    if is_tuple(t):
        return "(" + ",".join(subst_type(x, mapping) for x in tuple_elems(t)) + ")"
    ap = array_parts(t)
    if ap is not None:
        return "[" + subst_type(ap[0], mapping) + ";" + str(ap[1]) + "]"
    if is_fn_type(t):
        ptys, rt = fn_type_parts(t)
        return ("fn(" + ",".join(subst_type(x, mapping) for x in ptys)
                + ")->" + subst_type(rt, mapping))
    head, args = type_head(t)
    if args is not None:
        return head + "<" + ",".join(subst_type(a, mapping) for a in args) + ">"
    return t


def subst_assoc(t, assoc_map):
    """Substitute `Self::Assoc` references in a type string using `assoc_map`.

    Delegates to `rustinpeace.types.subst_assoc` so substitution is structural
    and free of prefix collisions.
    """
    if not assoc_map or "::" not in t:
        return t
    try:
        parsed = _ir.parse_type(t)
        ir_map = {k: _ir.parse_type(v) if isinstance(v, str) else v
                  for k, v in assoc_map.items()}
    except ValueError:
        return t
    res = _ir.subst_assoc(parsed, ir_map)
    return t if res is parsed else _format_compact(res)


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


BUILTIN_BOUNDS = ("Copy", "Clone", "PartialOrd", "Ord", "Eq", "PartialEq", "Display")


def normalize_type_alias(t):
    """Normalize known std type aliases.

    - `io::Result<T>` / `std::io::Result<T>` -> `Result<T,io::Error>`.
    - `std::io::Error` -> `io::Error`.
    """
    if t == "std::io::Error":
        return "io::Error"
    for prefix in ("io::Result<", "std::io::Result<"):
        if t.startswith(prefix) and t.endswith(">"):
            inner = t[len(prefix):-1]
            if len(split_args(inner)) == 1:
                return f"Result<{inner},io::Error>"
    for prefix in ("vec::IntoIter<", "std::vec::IntoIter<", "IntoIter<"):
        if t.startswith(prefix) and t.endswith(">"):
            inner = t[len(prefix):-1]
            if len(split_args(inner)) == 1:
                return f"Iter<{inner}>"
    for prefix in ("iter::Once<", "std::iter::Once<"):
        if t.startswith(prefix) and t.endswith(">"):
            inner = t[len(prefix):-1]
            if len(split_args(inner)) == 1:
                return f"Once<{inner}>"
    return t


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


def compat(expected, actual):
    """Loose compatibility: references are auto-dereffed, str/String mix."""
    e = normalize_type_alias(_strip_all_refs(expected))
    a = normalize_type_alias(_strip_all_refs(actual))
    if e in ("?", "_") or a in ("?", "_") or is_infer_var(e) or is_infer_var(a) or a == "!":
        return True
    if e == a:
        return True
    if e in ("str", "String") and a in ("str", "String"):
        return True
    # unsized slices: `&[T]` / `&mut [T]` (references already stripped by base).
    # Arrays, Vec<T> and other slices coerce to `[T]`; slices never coerce back.
    se = slice_elem(e)
    if se is not None:
        sa = slice_elem(a)
        if sa is not None:
            return compat(se, sa)
        ap = array_parts(a)
        if ap is not None:
            return compat(se, ap[0])
        ve = _ir.unwrap_generic(a, "Vec")
        if ve is not None:
            return compat(se, ve)
        if se in ("char", "str") and a in ("String", "str"):
            return True
        return False
    if is_tuple(e) and is_tuple(a):
        ee, aa = tuple_elems(e), tuple_elems(a)
        return len(ee) == len(aa) and all(compat(x, y) for x, y in zip(ee, aa))
    ape, apa = array_parts(e), array_parts(a)
    if ape is not None or apa is not None:
        if ape is None or apa is None:
            return False
        return ape[1] == apa[1] and compat(ape[0], apa[0])
    for ctor in ("Vec", "Option", "Iter", "Once"):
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
    if "?" not in t and "_" not in t:
        return False
    try:
        return _ir.contains_unknown(_ir.parse_type(t))
    except ValueError:
        return "?" in t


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

    def unify(self, a: str, b: str) -> bool:
        """Record a constraint `a == b`, binding inference variables when possible."""
        if a == b:
            return True
        try:
            ta = _ir.parse_type(a)
            tb = _ir.parse_type(b)
        except ValueError:
            return a == "?" or b == "?"
        ok, _ = self._inner.unify(ta, tb)
        return ok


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
                raise ValueError("positional index arguments like `{0}` are not supported in this compiler")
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
    span: object = None
    used: bool = False
    mut_used: bool = False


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


@dataclass
class Borrow:
    name: str
    kind: str                 # 'shared' | 'mut'
    depth: int
    span: object
    holder: Optional[str] = None   # reference variable that carries this borrow, if any
