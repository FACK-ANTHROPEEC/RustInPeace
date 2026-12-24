"""Shared checker data model and pure type/format helpers.

Everything here is pure string-in/string-out (or a small record): no state,
no compiler context. `checker.py` re-exports these names so existing imports
(`from .checker import base, parse_format, trait_attr`) keep working.
"""
import builtins
import keyword
from dataclasses import dataclass
from typing import Optional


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
    if t.startswith("&"):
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
    """Substitute `Self::Assoc` references in a type string using `assoc_map`."""
    if not assoc_map or "Self::" not in t:
        return t
    if t.startswith("Self::"):
        name = t[6:]
        if name in assoc_map:
            return assoc_map[name]
    if t.startswith("&mut "):
        return "&mut " + subst_assoc(t[5:], assoc_map)
    if t.startswith("&"):
        return "&" + subst_assoc(t[1:], assoc_map)
    if is_tuple(t):
        return "(" + ",".join(subst_assoc(x, assoc_map) for x in tuple_elems(t)) + ")"
    ap = array_parts(t)
    if ap is not None:
        return "[" + subst_assoc(ap[0], assoc_map) + ";" + str(ap[1]) + "]"
    se = slice_elem(t)
    if se is not None:
        return "[" + subst_assoc(se, assoc_map) + "]"
    if is_fn_type(t):
        ptys, rt = fn_type_parts(t)
        return ("fn(" + ",".join(subst_assoc(x, assoc_map) for x in ptys)
                + ")->" + subst_assoc(rt, assoc_map))
    head, args = type_head(t)
    if args is not None:
        return head + "<" + ",".join(subst_assoc(a, assoc_map) for a in args) + ">"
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


BUILTIN_BOUNDS = ("Copy", "Clone", "PartialOrd", "Ord", "Eq", "PartialEq", "Display")


def compat(expected, actual):
    """Loose compatibility: references are auto-dereffed, str/String mix."""
    e, a = base(expected), base(actual)
    # `&mut &mut T` reborrows as `&mut T`; strip any remaining reference layers.
    while e.startswith("&"):
        e = base(e)
    while a.startswith("&"):
        a = base(a)
    if e == "?" or a == "?" or is_infer_var(e) or is_infer_var(a) or a == "!":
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
        if a.startswith("Vec<") and a.endswith(">"):
            return compat(se, a[4:-1])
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


def is_infer_var(t):
    return len(t) >= 2 and t[0] == "?" and t[1:].isdigit()


class InferCtx:
    """Lightweight per-function local type-variable unification context."""

    def __init__(self):
        self._next = 0
        self._bindings = {}

    def fresh(self):
        name = f"?{self._next}"
        self._next += 1
        return name

    def resolve(self, t):
        if not self._bindings or "?" not in t:
            return t
        seen = set()
        cur = t
        while is_infer_var(cur) and cur in self._bindings and cur not in seen:
            seen.add(cur)
            cur = self._bindings[cur]
        if cur.startswith("&mut "):
            return "&mut " + self.resolve(cur[5:])
        if cur.startswith("&"):
            return "&" + self.resolve(cur[1:])
        if is_tuple(cur):
            return "(" + ",".join(self.resolve(x) for x in tuple_elems(cur)) + ")"
        ap = array_parts(cur)
        if ap is not None:
            return "[" + self.resolve(ap[0]) + ";" + str(ap[1]) + "]"
        se = slice_elem(cur)
        if se is not None:
            return "[" + self.resolve(se) + "]"
        if is_fn_type(cur):
            ptys, rt = fn_type_parts(cur)
            return ("fn(" + ",".join(self.resolve(x) for x in ptys)
                    + ")->" + self.resolve(rt))
        head, args = type_head(cur)
        if args is not None:
            return head + "<" + ",".join(self.resolve(a) for a in args) + ">"
        return cur

    def unify(self, a, b):
        """Record a constraint `a == b`, binding inference variables when possible."""
        ra = self.resolve(a)
        rb = self.resolve(b)
        if ra == rb:
            return True
        if is_infer_var(ra):
            if rb != "?" and ra not in rb:
                self._bindings[ra] = rb
            return True
        if is_infer_var(rb):
            if ra != "?" and rb not in ra:
                self._bindings[rb] = ra
            return True
        if ra == "?" or rb == "?":
            return True
        if ra.startswith("&mut ") and rb.startswith("&mut "):
            return self.unify(ra[5:], rb[5:])
        if ra.startswith("&") and rb.startswith("&"):
            return self.unify(ra[1:], rb[1:])
        if is_tuple(ra) and is_tuple(rb):
            ea, eb = tuple_elems(ra), tuple_elems(rb)
            if len(ea) != len(eb):
                return False
            return all(self.unify(x, y) for x, y in zip(ea, eb))
        ha, aa = type_head(ra)
        hb, ab = type_head(rb)
        if aa is not None and ab is not None and ha == hb and len(aa) == len(ab):
            return all(self.unify(x, y) for x, y in zip(aa, ab))
        return False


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


@dataclass
class Borrow:
    name: str
    kind: str                 # 'shared' | 'mut'
    depth: int
    span: object
    holder: Optional[str] = None   # reference variable that carries this borrow, if any
