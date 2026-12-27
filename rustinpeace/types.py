"""Immutable, structured Type IR and unification engine for RustInPeace.

Pure Python stdlib only. Designed to replace ad-hoc string-based type
manipulation in the checker while bridging cleanly to/from legacy type strings.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Collection, Mapping, Optional


# Canonical primitive type names recognized by the RustInPeace compiler.
# COPY_PRIMS mirrors `checker_types.COPY_PRIMS` (minus `()`, which is UnitType).
INT_PRIMS: frozenset[str] = frozenset({
    "i8", "i16", "i32", "i64", "i128", "isize",
    "u8", "u16", "u32", "u64", "u128", "usize",
})
FLOAT_PRIMS: frozenset[str] = frozenset({"f32", "f64"})
PRIM_NAMES: frozenset[str] = INT_PRIMS | FLOAT_PRIMS | frozenset({"bool", "char", "str"})
COPY_PRIM_NAMES: frozenset[str] = PRIM_NAMES


# ------------------------------------------------------------------ Type IR


@dataclass(frozen=True)
class Type:
    """Base class for all immutable type IR nodes."""

    def __str__(self) -> str:
        return format_type(self)


@dataclass(frozen=True)
class PrimType(Type):
    """Canonical primitive type (e.g. `i64`, `f64`, `bool`, `char`, `str`)."""

    name: str

    def __post_init__(self) -> None:
        if self.name not in PRIM_NAMES:
            raise ValueError(f"Unknown primitive type name: {self.name!r}")


@dataclass(frozen=True)
class UnitType(Type):
    """The unit type `()`."""


@dataclass(frozen=True)
class NeverType(Type):
    """The never / diverging type `!`."""


@dataclass(frozen=True)
class UnknownType(Type):
    """Internal unknown / error-recovery type `?`."""


@dataclass(frozen=True)
class WildcardType(Type):
    """Source-level wildcard / inferred placeholder type `_`."""


@dataclass(frozen=True)
class InferVar(Type):
    """Unification inference variable (`?0`, `?1`, ...)."""

    id: int

    def __post_init__(self) -> None:
        if isinstance(self.id, bool) or not isinstance(self.id, int) or self.id < 0:
            raise ValueError(f"InferVar id must be a non-negative int, got {self.id!r}")


@dataclass(frozen=True)
class ParamType(Type):
    """Generic type parameter (e.g. `T`, `E`, `K`, `V`)."""

    name: str

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("ParamType name must be non-empty")


@dataclass(frozen=True)
class RefType(Type):
    """Shared or mutable reference (`&T`, `&mut T`)."""

    inner: Type
    mut: bool = False


@dataclass(frozen=True)
class TupleType(Type):
    """Tuple type (`(A, B)`, `(A,)`)."""

    elems: tuple[Type, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.elems, tuple):
            object.__setattr__(self, "elems", tuple(self.elems))


@dataclass(frozen=True)
class ArrayType(Type):
    """Fixed-size array type (`[T; N]`)."""

    elem: Type
    length: int

    def __post_init__(self) -> None:
        if isinstance(self.length, bool) or not isinstance(self.length, int) or self.length < 0:
            raise ValueError(f"ArrayType length must be a non-negative int, got {self.length!r}")


@dataclass(frozen=True)
class PendingArrayType(Type):
    """Array prior to constant evaluation. The length key selects an AST node."""

    elem: Type
    length: str


@dataclass(frozen=True)
class SliceType(Type):
    """Unsized slice type (`[T]`)."""

    elem: Type


@dataclass(frozen=True)
class NamedType(Type):
    """Named struct/enum/std type with optional generic args (`Vec<i64>`, `HashMap<K, V>`)."""

    name: str
    args: tuple[Type, ...] = ()

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("NamedType name must be non-empty")
        if not isinstance(self.args, tuple):
            object.__setattr__(self, "args", tuple(self.args))


@dataclass(frozen=True)
class AssocType(Type):
    """Associated type projection (`Self::Item` or `<T as Iterator>::Item`)."""

    base: Type
    name: str
    trait: Optional[str] = None

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("AssocType name must be non-empty")


@dataclass(frozen=True)
class FnType(Type):
    """Function pointer type (`fn(A, B) -> R`)."""

    params: tuple[Type, ...]
    ret: Type

    def __post_init__(self) -> None:
        if not isinstance(self.params, tuple):
            object.__setattr__(self, "params", tuple(self.params))


# Canonical singleton constants for convenience.
UNIT = UnitType()
NEVER = NeverType()
UNKNOWN = UnknownType()
WILDCARD = WildcardType()


# ------------------------------------------------------------------ Formatting


def compact_tuple(elements) -> str:
    """A comma distinguishes a singleton tuple from a parenthesized type."""
    parts = tuple(elements)
    return "(" + ",".join(parts) + ("," if len(parts) == 1 else "") + ")"


def format_type(t: Type) -> str:
    """Format a structured `Type` into canonical Rust type syntax."""
    if isinstance(t, PrimType):
        return t.name
    if isinstance(t, UnitType):
        return "()"
    if isinstance(t, NeverType):
        return "!"
    if isinstance(t, UnknownType):
        return "?"
    if isinstance(t, WildcardType):
        return "_"
    if isinstance(t, InferVar):
        return f"?{t.id}"
    if isinstance(t, ParamType):
        return t.name
    if isinstance(t, RefType):
        prefix = "&mut " if t.mut else "&"
        return prefix + format_type(t.inner)
    if isinstance(t, TupleType):
        if len(t.elems) == 0:
            return "()"
        if len(t.elems) == 1:
            return f"({format_type(t.elems[0])},)"
        return "(" + ", ".join(format_type(e) for e in t.elems) + ")"
    if isinstance(t, (ArrayType, PendingArrayType)):
        return f"[{format_type(t.elem)}; {t.length}]"
    if isinstance(t, SliceType):
        return f"[{format_type(t.elem)}]"
    if isinstance(t, NamedType):
        if not t.args:
            return t.name
        return f"{t.name}<{', '.join(format_type(a) for a in t.args)}>"
    if isinstance(t, AssocType):
        if t.trait is not None:
            return f"<{format_type(t.base)} as {t.trait}>::{t.name}"
        return f"{format_type(t.base)}::{t.name}"
    if isinstance(t, FnType):
        params = ", ".join(format_type(p) for p in t.params)
        return f"fn({params}) -> {format_type(t.ret)}"
    raise TypeError(f"Unsupported Type node: {type(t).__name__}")


# ------------------------------------------------------------------ Parsing


def _is_ident_start(ch: str) -> bool:
    return ch.isalpha() or ch == "_"


def _is_ident_part(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


class _TypeParser:
    """Recursive-descent parser for Rust type syntax."""

    def __init__(self, src: str, type_params: frozenset[str] = frozenset()) -> None:
        self.src = src
        self.n = len(src)
        self.pos = 0
        self.type_params = type_params

    def _skip_ws(self) -> None:
        while self.pos < self.n and self.src[self.pos].isspace():
            self.pos += 1

    def _peek(self) -> str:
        self._skip_ws()
        if self.pos >= self.n:
            return ""
        return self.src[self.pos]

    def _expect(self, tok: str) -> None:
        self._skip_ws()
        if not self.src.startswith(tok, self.pos):
            found = self.src[self.pos:self.pos + 12] or "<eof>"
            raise ValueError(f"Expected {tok!r} at offset {self.pos} in {self.src!r}, got {found!r}")
        self.pos += len(tok)

    def _consume_keyword(self, kw: str) -> bool:
        self._skip_ws()
        end = self.pos + len(kw)
        if not self.src.startswith(kw, self.pos):
            return False
        if end < self.n and _is_ident_part(self.src[end]):
            return False
        self.pos = end
        return True

    def _read_ident(self) -> str:
        self._skip_ws()
        if self.pos >= self.n or not _is_ident_start(self.src[self.pos]):
            found = self.src[self.pos:self.pos + 12] or "<eof>"
            raise ValueError(f"Expected identifier at offset {self.pos} in {self.src!r}, got {found!r}")
        start = self.pos
        while self.pos < self.n and _is_ident_part(self.src[self.pos]):
            self.pos += 1
        return self.src[start:self.pos]

    def _read_int(self) -> int:
        self._skip_ws()
        start = self.pos
        while self.pos < self.n and self.src[self.pos].isdigit():
            self.pos += 1
        if self.pos == start:
            found = self.src[self.pos:self.pos + 12] or "<eof>"
            raise ValueError(f"Expected integer literal at offset {self.pos} in {self.src!r}, got {found!r}")
        return int(self.src[start:self.pos])

    def parse(self) -> Type:
        t = self._parse_type()
        self._skip_ws()
        if self.pos != self.n:
            raise ValueError(
                f"Unexpected trailing input {self.src[self.pos:]!r} at offset {self.pos} in {self.src!r}"
            )
        return t

    def _parse_type(self) -> Type:
        ch = self._peek()
        if not ch:
            raise ValueError(f"Unexpected end of type expression in {self.src!r}")
        if ch == "&":
            self.pos += 1
            is_mut = self._consume_keyword("mut")
            inner = self._parse_type()
            return RefType(inner=inner, mut=is_mut)
        if ch == "!":
            self.pos += 1
            return NEVER
        if ch == "?":
            self.pos += 1
            start = self.pos
            while self.pos < self.n and self.src[self.pos].isdigit():
                self.pos += 1
            if self.pos > start:
                return InferVar(int(self.src[start:self.pos]))
            return UNKNOWN
        if ch == "(":
            return self._parse_tuple_or_unit()
        if ch == "[":
            return self._parse_array_or_slice()
        if ch == "<":
            return self._parse_qualified_assoc()
        if _is_ident_start(ch):
            # Check for `fn(...) -> ...` function pointer type.
            save = self.pos
            ident = self._read_ident()
            if ident == "fn" and self._peek() == "(":
                return self._parse_fn_rest()
            if ident == "dyn":
                inner = self._parse_path_or_named()
                return NamedType(f"dyn {format_type(inner)}")
            if ident == "_" and not self._peek_path_sep() and self._peek() != "<":
                return WILDCARD
            self.pos = save
            return self._parse_path_or_named()
        raise ValueError(f"Unexpected character {ch!r} at offset {self.pos} in {self.src!r}")

    def _peek_path_sep(self) -> bool:
        self._skip_ws()
        return self.src.startswith("::", self.pos)

    def _parse_fn_rest(self) -> FnType:
        self._expect("(")
        params: list[Type] = []
        if self._peek() != ")":
            while True:
                params.append(self._parse_type())
                if self._peek() == ",":
                    self.pos += 1
                    if self._peek() == ")":
                        break
                    continue
                break
        self._expect(")")
        self._skip_ws()
        if self.src.startswith("->", self.pos):
            self.pos += 2
            ret = self._parse_type()
        else:
            ret = UNIT
        return FnType(params=tuple(params), ret=ret)

    def _parse_tuple_or_unit(self) -> Type:
        self._expect("(")
        if self._peek() == ")":
            self.pos += 1
            return UNIT
        first = self._parse_type()
        if self._peek() == ")":
            self.pos += 1
            # Parenthesized grouping `(T)` unwraps to `T`.
            return first
        elems: list[Type] = [first]
        self._expect(",")
        while self._peek() != ")":
            elems.append(self._parse_type())
            if self._peek() == ",":
                self.pos += 1
                if self._peek() == ")":
                    break
                continue
            break
        self._expect(")")
        return TupleType(tuple(elems))

    def _parse_array_or_slice(self) -> Type:
        self._expect("[")
        elem = self._parse_type()
        if self._peek() == ";":
            self.pos += 1
            if self._peek() == "@":
                start = self.pos
                self.pos += 1
                self._read_int()
                self._expect(".")
                self._read_int()
                key = self.src[start:self.pos]
                self._expect("]")
                return PendingArrayType(elem, key)
            length = self._read_int()
            self._expect("]")
            return ArrayType(elem=elem, length=length)
        self._expect("]")
        return SliceType(elem=elem)

    def _parse_qualified_assoc(self) -> AssocType:
        self._expect("<")
        base = self._parse_type()
        if not self._consume_keyword("as"):
            raise ValueError(
                f"Expected 'as' in qualified associated type at offset {self.pos} in {self.src!r}"
            )
        trait_parts = [self._read_ident()]
        while self._peek_path_sep():
            self.pos += 2
            trait_parts.append(self._read_ident())
        trait_name = "::".join(trait_parts)
        self._expect(">")
        self._expect("::")
        assoc_name = self._read_ident()
        node: Type = AssocType(base=base, name=assoc_name, trait=trait_name)
        while self._peek_path_sep():
            self.pos += 2
            node = AssocType(base=node, name=self._read_ident())
        return node

    def _parse_type_args(self) -> tuple[Type, ...]:
        self._expect("<")
        args: list[Type] = []
        if self._peek() != ">":
            while True:
                args.append(self._parse_type())
                if self._peek() == ",":
                    self.pos += 1
                    if self._peek() == ">":
                        break
                    continue
                break
        self._expect(">")
        return tuple(args)

    def _parse_path_or_named(self) -> Type:
        segments: list[tuple[str, Optional[tuple[Type, ...]]]] = []
        name = self._read_ident()
        args = self._parse_type_args() if self._peek() == "<" else None
        segments.append((name, args))

        while self._peek_path_sep():
            self.pos += 2
            seg_name = self._read_ident()
            seg_args = self._parse_type_args() if self._peek() == "<" else None
            segments.append((seg_name, seg_args))

        if len(segments) == 1:
            seg_name, seg_args = segments[0]
            if seg_args is None:
                if seg_name in PRIM_NAMES:
                    return PrimType(seg_name)
                if seg_name in self.type_params:
                    return ParamType(seg_name)
                return NamedType(seg_name)
            return NamedType(seg_name, seg_args)

        # Multi-segment path:
        # 1. If the head is `Self`, a known type param, or carries generic args
        #    while trailing segments are bare names, treat as AssocType chain.
        first_name, first_args = segments[0]
        if first_name == "Self" or first_name in self.type_params or first_args is not None:
            base: Type = (
                NamedType(first_name, first_args)
                if first_args is not None
                else (ParamType(first_name) if first_name in self.type_params else NamedType(first_name))
            )
            for seg_name, seg_args in segments[1:]:
                if seg_args is not None:
                    # Fallback for unusual qualified generic like `foo<T>::bar<U>`
                    base = NamedType(f"{format_type(base)}::{seg_name}", seg_args)
                else:
                    base = AssocType(base=base, name=seg_name)
            return base

        # 2. Otherwise treat as a module-qualified NamedType (e.g. `std::collections::HashMap<K, V>`).
        last_name, last_args = segments[-1]
        full_name = "::".join(s for s, _ in segments)
        if last_args is not None:
            return NamedType(full_name, last_args)
        return NamedType(full_name)


def parse_type(s: str, *, type_params: Optional[Collection[str]] = None) -> Type:
    """Parse a Rust type string into a structured `Type` IR node.

    Raises `ValueError` on empty or malformed input.
    """
    if not isinstance(s, str):
        raise TypeError(f"parse_type expects str, got {type(s).__name__}")
    stripped = s.strip()
    if not stripped:
        raise ValueError("Cannot parse empty type string")
    tparams = frozenset(type_params) if type_params else frozenset()
    return _TypeParser(stripped, type_params=tparams).parse()


# ------------------------------------------------------------------ Predicates & Transforms


def is_copy(t: Type) -> bool:
    """Return True if `t` implements Copy under RustInPeace's type rules."""
    if isinstance(t, (RefType, PrimType, UnitType, NeverType, FnType)):
        return True
    if isinstance(t, TupleType):
        return all(is_copy(e) for e in t.elems)
    if isinstance(t, ArrayType):
        return is_copy(t.elem)
    if isinstance(t, NamedType) and t.name in ("Option", "Result"):
        return all(is_copy(a) for a in t.args)
    return False


def strip_refs(t: Type) -> Type:
    """Strip all outer `RefType` layers (`&mut &T` -> `T`)."""
    cur = t
    while isinstance(cur, RefType):
        cur = cur.inner
    return cur


# ------------------------------------------------------------------ String-bridge helpers


def is_ref(t: object) -> bool:
    """Return True if `t` (structured `Type` or string) is a shared or mutable reference."""
    if isinstance(t, RefType):
        return True
    return isinstance(t, str) and t.startswith("&")


def is_mut_ref(t: object) -> bool:
    """Return True if `t` (structured `Type` or string) is a mutable reference (`&mut T`)."""
    if isinstance(t, RefType):
        return t.mut
    return isinstance(t, str) and t.startswith("&mut ")


def strip_ref_once(t: str) -> str:
    """Strip a single outer `&` or `&mut ` layer from a type string."""
    if t.startswith("&mut "):
        return t[5:]
    if t.startswith("&"):
        return t[1:]
    return t


def strip_all_refs(t: str) -> str:
    """Strip all outer `&` / `&mut ` layers from a type string."""
    if not t.startswith("&"):
        return t
    try:
        return format_type(strip_refs(parse_type(t)))
    except ValueError:
        cur = t
        while cur.startswith("&"):
            cur = strip_ref_once(cur)
        return cur


def unwrap_generic_args(t: str, name: str) -> Optional[tuple[str, ...]]:
    """If `t` is `name<A, B, ...>` (after stripping outer refs), return formatted args tuple."""
    try:
        node = strip_refs(parse_type(t))
    except ValueError:
        return None
    if isinstance(node, NamedType) and node.name == name and node.args:
        return tuple(format_type(a) for a in node.args)
    return None


def unwrap_generic(t: str, name: str) -> Optional[str]:
    """If `t` is a single-arg generic `name<T>`, return formatted `T`; else `None`."""
    args = unwrap_generic_args(t, name)
    if args is not None and len(args) == 1:
        return args[0]
    return None


def make_option(inner: str) -> str:
    """Format `Option<inner>`."""
    return f"Option<{inner}>"


def make_result(ok: str, err: str) -> str:
    """Format `Result<ok, err>`."""
    return f"Result<{ok}, {err}>"


def make_vec(elem: str) -> str:
    """Format `Vec<elem>`."""
    return f"Vec<{elem}>"


def free_infer_vars(t: Type) -> set[int]:
    """Collect the IDs of all `InferVar` nodes occurring in `t`."""
    out: set[int] = set()
    _collect_infer_vars(t, out)
    return out


def _collect_infer_vars(t: Type, out: set[int]) -> None:
    if isinstance(t, InferVar):
        out.add(t.id)
    elif isinstance(t, RefType):
        _collect_infer_vars(t.inner, out)
    elif isinstance(t, TupleType):
        for e in t.elems:
            _collect_infer_vars(e, out)
    elif isinstance(t, (ArrayType, SliceType)):
        _collect_infer_vars(t.elem, out)
    elif isinstance(t, NamedType):
        for a in t.args:
            _collect_infer_vars(a, out)
    elif isinstance(t, AssocType):
        _collect_infer_vars(t.base, out)
    elif isinstance(t, FnType):
        for p in t.params:
            _collect_infer_vars(p, out)
        _collect_infer_vars(t.ret, out)


def contains_unknown(t: Type) -> bool:
    """Return True if `t` contains any `UnknownType`, `WildcardType`, or `InferVar`."""
    if isinstance(t, (UnknownType, WildcardType, InferVar)):
        return True
    if isinstance(t, RefType):
        return contains_unknown(t.inner)
    if isinstance(t, TupleType):
        return any(contains_unknown(e) for e in t.elems)
    if isinstance(t, (ArrayType, SliceType)):
        return contains_unknown(t.elem)
    if isinstance(t, NamedType):
        return any(contains_unknown(a) for a in t.args)
    if isinstance(t, AssocType):
        return contains_unknown(t.base)
    if isinstance(t, FnType):
        return any(contains_unknown(p) for p in t.params) or contains_unknown(t.ret)
    return False


def subst_type_params(t: Type, mapping: Mapping[str, Type]) -> Type:
    """Substitute generic type parameters (and bare `Self` / named vars) in `t`."""
    if not mapping:
        return t
    if isinstance(t, ParamType):
        return mapping.get(t.name, t)
    if isinstance(t, NamedType):
        if not t.args and t.name in mapping:
            return mapping[t.name]
        if not t.args:
            return t
        new_args = tuple(subst_type_params(a, mapping) for a in t.args)
        if new_args == t.args:
            return t
        return NamedType(t.name, new_args)
    if isinstance(t, RefType):
        new_inner = subst_type_params(t.inner, mapping)
        return t if new_inner is t.inner else RefType(new_inner, mut=t.mut)
    if isinstance(t, TupleType):
        new_elems = tuple(subst_type_params(e, mapping) for e in t.elems)
        return t if new_elems == t.elems else TupleType(new_elems)
    if isinstance(t, (ArrayType, PendingArrayType)):
        new_elem = subst_type_params(t.elem, mapping)
        return t if new_elem is t.elem else type(t)(new_elem, t.length)
    if isinstance(t, SliceType):
        new_elem = subst_type_params(t.elem, mapping)
        return t if new_elem is t.elem else SliceType(new_elem)
    if isinstance(t, AssocType):
        new_base = subst_type_params(t.base, mapping)
        return t if new_base is t.base else AssocType(new_base, t.name, t.trait)
    if isinstance(t, FnType):
        new_params = tuple(subst_type_params(p, mapping) for p in t.params)
        new_ret = subst_type_params(t.ret, mapping)
        if new_params == t.params and new_ret is t.ret:
            return t
        return FnType(new_params, new_ret)
    return t


def subst_assoc(t: Type, assoc_map: Mapping[str, Type]) -> Type:
    """Substitute associated types (e.g. `Self::Item`) structurally without prefix collisions.

    Keys in `assoc_map` may be:
    - bare associated type names like `"Item"` (matches `Self::Item` only, exact name)
    - fully qualified forms like `"Self::Item"` or `"<T as Iterator>::Item"`
    """
    if not assoc_map:
        return t
    if isinstance(t, AssocType):
        new_base = subst_assoc(t.base, assoc_map)
        rebuilt = t if new_base is t.base else AssocType(new_base, t.name, t.trait)
        full_key = format_type(rebuilt)
        if full_key in assoc_map:
            return assoc_map[full_key]
        if (
            rebuilt.trait is None
            and isinstance(rebuilt.base, NamedType)
            and rebuilt.base.name == "Self"
            and not rebuilt.base.args
            and rebuilt.name in assoc_map
        ):
            return assoc_map[rebuilt.name]
        return rebuilt
    if isinstance(t, RefType):
        new_inner = subst_assoc(t.inner, assoc_map)
        return t if new_inner is t.inner else RefType(new_inner, mut=t.mut)
    if isinstance(t, TupleType):
        new_elems = tuple(subst_assoc(e, assoc_map) for e in t.elems)
        return t if new_elems == t.elems else TupleType(new_elems)
    if isinstance(t, ArrayType):
        new_elem = subst_assoc(t.elem, assoc_map)
        return t if new_elem is t.elem else ArrayType(new_elem, t.length)
    if isinstance(t, SliceType):
        new_elem = subst_assoc(t.elem, assoc_map)
        return t if new_elem is t.elem else SliceType(new_elem)
    if isinstance(t, NamedType):
        if not t.args:
            return t
        new_args = tuple(subst_assoc(a, assoc_map) for a in t.args)
        return t if new_args == t.args else NamedType(t.name, new_args)
    if isinstance(t, FnType):
        new_params = tuple(subst_assoc(p, assoc_map) for p in t.params)
        new_ret = subst_assoc(t.ret, assoc_map)
        if new_params == t.params and new_ret is t.ret:
            return t
        return FnType(new_params, new_ret)
    return t


# ------------------------------------------------------------------ Unification Engine


class InferCtx:
    """Per-function type-variable unification context over structured `Type` IR."""

    def __init__(self, *, coerce_never: bool = True) -> None:
        self._next: int = 0
        self._bindings: dict[int, Type] = {}
        self.coerce_never: bool = coerce_never

    def fresh(self) -> InferVar:
        """Allocate and return a fresh inference variable."""
        var = InferVar(self._next)
        self._next += 1
        return var

    def resolve(self, t: Type) -> Type:
        """Recursively substitute bound inference variables, safely breaking cycles."""
        if not self._bindings:
            return t
        return self._resolve(t, frozenset())

    def _resolve(self, t: Type, active: frozenset[int]) -> Type:
        local_seen: set[int] = set()
        cur = t
        while isinstance(cur, InferVar):
            if cur.id in active or cur.id in local_seen:
                return cur
            if cur.id not in self._bindings:
                return cur
            local_seen.add(cur.id)
            cur = self._bindings[cur.id]

        next_active = active | local_seen
        if isinstance(cur, RefType):
            new_inner = self._resolve(cur.inner, next_active)
            return cur if new_inner is cur.inner else RefType(new_inner, mut=cur.mut)
        if isinstance(cur, TupleType):
            new_elems = tuple(self._resolve(e, next_active) for e in cur.elems)
            return cur if new_elems == cur.elems else TupleType(new_elems)
        if isinstance(cur, ArrayType):
            new_elem = self._resolve(cur.elem, next_active)
            return cur if new_elem is cur.elem else ArrayType(new_elem, cur.length)
        if isinstance(cur, SliceType):
            new_elem = self._resolve(cur.elem, next_active)
            return cur if new_elem is cur.elem else SliceType(new_elem)
        if isinstance(cur, NamedType):
            if not cur.args:
                return cur
            new_args = tuple(self._resolve(a, next_active) for a in cur.args)
            return cur if new_args == cur.args else NamedType(cur.name, new_args)
        if isinstance(cur, AssocType):
            new_base = self._resolve(cur.base, next_active)
            return cur if new_base is cur.base else AssocType(new_base, cur.name, cur.trait)
        if isinstance(cur, FnType):
            new_params = tuple(self._resolve(p, next_active) for p in cur.params)
            new_ret = self._resolve(cur.ret, next_active)
            if new_params == cur.params and new_ret is cur.ret:
                return cur
            return FnType(new_params, new_ret)
        return cur

    def unify(
        self,
        a: Type,
        b: Type,
        *,
        coerce_never: Optional[bool] = None,
    ) -> tuple[bool, Type]:
        """Structurally unify `a` and `b`.

        Returns `(True, unified_type)` on success, or `(False, resolved_a)` on mismatch.
        Performs an occurs check before binding an `InferVar`. Constraints
        from an unsuccessful attempt never escape into the next candidate.
        """
        previous = self._bindings.copy()
        ok, result = self._unify(a, b, coerce_never=coerce_never)
        if not ok:
            self._bindings = previous
            return False, self.resolve(a)
        return True, result

    def _unify(self, a: Type, b: Type, *, coerce_never: Optional[bool]):
        use_never = self.coerce_never if coerce_never is None else coerce_never
        ra = self.resolve(a)
        rb = self.resolve(b)

        if ra == rb:
            return True, ra

        if isinstance(ra, InferVar):
            if isinstance(rb, (UnknownType, WildcardType)):
                return True, ra
            if ra.id in free_infer_vars(rb):
                return False, ra
            self._bindings[ra.id] = rb
            return True, rb

        if isinstance(rb, InferVar):
            if isinstance(ra, (UnknownType, WildcardType)):
                return True, rb
            if rb.id in free_infer_vars(ra):
                return False, rb
            self._bindings[rb.id] = ra
            return True, ra

        if isinstance(ra, (UnknownType, WildcardType)):
            return True, rb
        if isinstance(rb, (UnknownType, WildcardType)):
            return True, ra

        if use_never:
            if isinstance(ra, NeverType):
                return True, rb
            if isinstance(rb, NeverType):
                return True, ra

        if isinstance(ra, RefType) and isinstance(rb, RefType):
            if ra.mut != rb.mut:
                return False, ra
            ok, inner = self._unify(ra.inner, rb.inner, coerce_never=use_never)
            return (True, RefType(inner, mut=ra.mut)) if ok else (False, ra)

        if isinstance(ra, TupleType) and isinstance(rb, TupleType):
            if len(ra.elems) != len(rb.elems):
                return False, ra
            unified_elems: list[Type] = []
            for ea, eb in zip(ra.elems, rb.elems):
                ok, u = self._unify(ea, eb, coerce_never=use_never)
                if not ok:
                    return False, ra
                unified_elems.append(u)
            return True, TupleType(tuple(unified_elems))

        if isinstance(ra, ArrayType) and isinstance(rb, ArrayType):
            if ra.length != rb.length:
                return False, ra
            ok, elem = self._unify(ra.elem, rb.elem, coerce_never=use_never)
            return (True, ArrayType(elem, ra.length)) if ok else (False, ra)

        if isinstance(ra, SliceType) and isinstance(rb, SliceType):
            ok, elem = self._unify(ra.elem, rb.elem, coerce_never=use_never)
            return (True, SliceType(elem)) if ok else (False, ra)

        if isinstance(ra, NamedType) and isinstance(rb, NamedType):
            if ra.name != rb.name or len(ra.args) != len(rb.args):
                return False, ra
            unified_args: list[Type] = []
            for aa, ab in zip(ra.args, rb.args):
                ok, u = self._unify(aa, ab, coerce_never=use_never)
                if not ok:
                    return False, ra
                unified_args.append(u)
            return True, NamedType(ra.name, tuple(unified_args))

        if isinstance(ra, AssocType) and isinstance(rb, AssocType):
            if ra.name != rb.name or ra.trait != rb.trait:
                return False, ra
            ok, base = self._unify(ra.base, rb.base, coerce_never=use_never)
            return (True, AssocType(base, ra.name, ra.trait)) if ok else (False, ra)

        if isinstance(ra, FnType) and isinstance(rb, FnType):
            if len(ra.params) != len(rb.params):
                return False, ra
            unified_params: list[Type] = []
            for pa, pb in zip(ra.params, rb.params):
                ok, u = self._unify(pa, pb, coerce_never=use_never)
                if not ok:
                    return False, ra
                unified_params.append(u)
            ok, ret = self._unify(ra.ret, rb.ret, coerce_never=use_never)
            if not ok:
                return False, ra
            return True, FnType(tuple(unified_params), ret)

        return False, ra


def visible_from(def_path, visibility, from_path):
    """Return True if an item defined in `def_path` with `visibility` is
    accessible from module `from_path`.

    Module paths are tuples of names; the crate root is `()`.
    Visibility scopes mirror Rust: private/`self` items are visible in the
    defining module and its descendants, `pub(super)` in the parent module and
    its descendants, `pub(crate)`/`pub` everywhere, and `pub(in path)` in the
    given module and its descendants.
    """
    def_path = tuple(def_path)
    from_path = tuple(from_path)
    if visibility in ("pub", "crate"):
        return True
    if not visibility or visibility == "private" or visibility == "self":
        base = def_path
    elif visibility == "super":
        base = def_path[:-1]
    elif visibility.startswith("in:"):
        spec = visibility[3:].strip()
        parts = [p for p in spec.split("::") if p and p not in ("crate", "")]
        if spec.startswith("super"):
            base = def_path
            for _ in range(spec.count("super")):
                base = base[:-1]
            rest = [p for p in spec.split("::") if p not in ("super", "")]
            base = base + tuple(rest)
        else:
            base = tuple(parts)
    else:
        base = def_path
    if len(from_path) < len(base):
        return False
    return from_path[:len(base)] == base
