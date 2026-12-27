"""AST node definitions for rustinpeace.

Every node carries a Span so the diagnostics can point at source like rustc does.
"""
from dataclasses import dataclass, field, fields
from functools import lru_cache
from typing import Optional


@dataclass
class Span:
    line: int
    col: int
    end_line: int
    end_col: int
    file: str = ""


def _default_span():
    return Span(1, 1, 1, 1)


@lru_cache(maxsize=256)
def node_fields(cls):
    """Share field names across AST passes without caching mutable nodes."""
    return tuple(f.name for f in fields(cls) if f.name != "span")


# ---------------------------------------------------------------- expressions

@dataclass
class IntLit:
    value: int
    span: Span = field(default_factory=_default_span)
    suffix: str = ""


@dataclass
class FloatLit:
    value: float
    span: Span = field(default_factory=_default_span)
    suffix: str = ""


@dataclass
class ByteStrLit:
    value: bytes
    span: Span = field(default_factory=_default_span)


@dataclass
class StrLit:
    value: str
    span: Span = field(default_factory=_default_span)


@dataclass
class BoolLit:
    value: bool
    span: Span = field(default_factory=_default_span)


@dataclass
class CharLit:
    value: str
    span: Span = field(default_factory=_default_span)


@dataclass
class Ident:
    name: str
    span: Span = field(default_factory=_default_span)
    turbofish: Optional[list] = None
    resolved_item: bool = False  # the resolver selected an item, never a local


@dataclass
class Path:
    parts: list
    span: Span = field(default_factory=_default_span)
    turbofish: Optional[list] = None
    owner_args: Optional[list] = None  # the T in Type::<T>::method::<U>


@dataclass
class Unary:
    op: str          # '-', '!', '*', '&', '&mut'
    expr: object
    span: Span = field(default_factory=_default_span)


@dataclass
class Cast:
    expr: object
    ty: str
    span: Span = field(default_factory=_default_span)


@dataclass
class Binary:
    op: str
    left: object
    right: object
    span: Span = field(default_factory=_default_span)


@dataclass
class Call:
    callee: object
    args: list
    span: Span = field(default_factory=_default_span)


@dataclass
class MethodCall:
    recv: object
    name: str
    args: list
    span: Span = field(default_factory=_default_span)
    turbofish: Optional[list] = None   # `collect::<Vec<String>>()` type args


@dataclass
class Field:
    recv: object
    name: str
    span: Span = field(default_factory=_default_span)


@dataclass
class Index:
    recv: object
    index: object
    span: Span = field(default_factory=_default_span)


@dataclass
class Macro:
    name: str                  # println, print, format, vec, panic
    fmt: Optional[str] = None
    args: list = field(default_factory=list)
    repeat: bool = False       # vec![x; n]
    span: Span = field(default_factory=_default_span)
    format_names: list = field(default_factory=list)  # (name, index) in formatting arguments
    debug_only: bool = False


@dataclass
class WriteMacro:
    target: object
    fmt: Optional[str] = None
    args: list = field(default_factory=list)
    newline: bool = False
    span: Span = field(default_factory=_default_span)
    format_names: list = field(default_factory=list)  # (name, index) in formatting arguments


@dataclass
class StructLit:
    name: str
    fields: list               # list of (field_name, expr)
    span: Span = field(default_factory=_default_span)
    turbofish: Optional[list] = None
    update: Optional[object] = None   # the base in S { field, ..base }


@dataclass
class Range:
    start: object
    end: object
    inclusive: bool
    span: Span = field(default_factory=_default_span)


@dataclass
class IfExpr:
    cond: object
    then: object               # Block
    els: Optional[object]      # Block or None
    span: Span = field(default_factory=_default_span)


@dataclass
class Arm:
    pattern: object
    body: object               # Block
    span: Span = field(default_factory=_default_span)
    guard: Optional[object] = None


@dataclass
class MatchExpr:
    scrut: object
    arms: list
    span: Span = field(default_factory=_default_span)


@dataclass
class IfLetExpr:
    pattern: object
    value: object
    then: object               # Block
    els: Optional[object]      # Block or None
    span: Span = field(default_factory=_default_span)


@dataclass
class BlockExpr:
    block: object              # Block
    span: Span = field(default_factory=_default_span)


@dataclass
class TryExpr:
    expr: object
    span: Span = field(default_factory=_default_span)


@dataclass
class ArrayLit:
    items: list                # [a, b, c] -> items; [v; n] -> [v, n]
    repeat: bool = False
    span: Span = field(default_factory=_default_span)


@dataclass
class TupleLit:
    items: list
    span: Span = field(default_factory=_default_span)


@dataclass
class ClosureParam:
    name: Optional[str] = None      # simple identifier parameter
    ty: Optional[str] = None        # explicit annotation, if any
    pat: Optional[object] = None    # pattern parameter, e.g. `|(i, x)|`
    mutable: bool = False
    span: Span = field(default_factory=_default_span)


@dataclass
class Closure:
    params: list                    # list[ClosureParam]
    body: object                    # expression or BlockExpr
    span: Span = field(default_factory=_default_span)
    move: bool = False              # `move |...| ...`
    return_type: Optional[str] = None


@dataclass
class Assign:
    place: object
    value: object
    span: Span = field(default_factory=_default_span)
    op: Optional[str] = None      # compound assignment: "+", "-", "*", "/", "%"


# ------------------------------------------------------------------- patterns

@dataclass
class PatWild:
    span: Span = field(default_factory=_default_span)


@dataclass
class PatIdent:
    name: str
    span: Span = field(default_factory=_default_span)
    is_ref: bool = False
    is_mut: bool = False
    subpat: object = None


@dataclass
class PatLit:
    kind: str                  # int, str, bool
    value: object
    span: Span = field(default_factory=_default_span)


@dataclass
class PatRange:
    start: Optional[PatLit]
    end: Optional[PatLit]
    inclusive: bool
    span: Span = field(default_factory=_default_span)


@dataclass
class PatPath:
    parts: list
    sub: list
    span: Span = field(default_factory=_default_span)
    field_names: Optional[list] = None  # parallel to sub in a record pattern
    rest: bool = False


@dataclass
class PatRef:
    sub: object
    mutable: bool = False
    span: Span = field(default_factory=_default_span)


@dataclass
class PatTuple:
    items: list
    span: Span = field(default_factory=_default_span)


@dataclass
class PatSlice(PatTuple):
    # The rest slot is present in items (a wildcard or a binding).
    rest_index: Optional[int] = None


@dataclass
class PatOr:
    alts: list
    span: Span = field(default_factory=_default_span)


@dataclass
class PatAt:
    name: str
    sub: object
    span: Span = field(default_factory=_default_span)


# ---------------------------------------------------------------- statements

@dataclass
class Block:
    stmts: list
    tail: Optional[object]
    span: Span = field(default_factory=_default_span)
    # Items are visible throughout the block, including before their source
    # position. The resolver lowers them separately from executable statements.
    items: list = field(default_factory=list)


@dataclass
class Let:
    name: Optional[str]
    ty: Optional[str]
    value: object
    mutable: bool
    span: Span = field(default_factory=_default_span)
    pat: Optional[object] = None        # shares the match pattern grammar
    else_block: Optional["Block"] = None


@dataclass
class ExprStmt:
    expr: object
    span: Span = field(default_factory=_default_span)


@dataclass
class Return:
    expr: Optional[object]
    span: Span = field(default_factory=_default_span)


@dataclass
class While:
    cond: object
    body: Block
    span: Span = field(default_factory=_default_span)


@dataclass
class WhileLet:
    pattern: object
    value: object
    body: Block
    span: Span = field(default_factory=_default_span)


@dataclass
class Loop:
    body: Block
    span: Span = field(default_factory=_default_span)


@dataclass
class For:
    var: Optional[str]
    iter: object
    body: Block
    span: Span = field(default_factory=_default_span)
    pat: Optional[object] = None    # pattern form: `for (i, x) in ...`


@dataclass
class Break:
    span: Span = field(default_factory=_default_span)
    value: Optional[object] = None


@dataclass
class Continue:
    span: Span = field(default_factory=_default_span)


@dataclass
class UnsafeStmt:
    body: Block
    span: Span = field(default_factory=_default_span)


# -------------------------------------------------------------------- items

@dataclass
class TypeParam:
    name: str
    bounds: list = field(default_factory=list)   # e.g. ['Copy']
    span: Span = field(default_factory=_default_span)
    outlives: list = field(default_factory=list)
    # Separate from positional trait arguments so arity and lookup stay exact.
    equalities: list = field(default_factory=list)  # (trait, associated name, type)
    anonymous: bool = False
    maybe_unsized: bool = False
    predicates: dict = field(default_factory=dict)  # bounds on &T, &mut T or T::Assoc


@dataclass
class Param:
    name: str
    ty: str
    mutable: bool = False
    span: Span = field(default_factory=_default_span)


@dataclass
class FnDecl:
    name: str
    params: list               # list[Param]
    ret: str
    body: Block
    span: Span = field(default_factory=_default_span)
    tparams: list = field(default_factory=list)     # list[TypeParam]
    allows: list = field(default_factory=list)      # #[allow(...)] lints
    is_const: bool = False                          # `const fn`
    visibility: str = "private"                     # `pub`, `pub(crate)`, `pub(super)`, ...
    attrs: list = field(default_factory=list)


@dataclass
class TypeAlias:
    name: str
    ty: str
    span: Span = field(default_factory=_default_span)
    tparams: list = field(default_factory=list)
    allows: list = field(default_factory=list)
    visibility: str = "private"


@dataclass
class StructDecl:
    name: str
    fields: list               # list[(name, type)]
    span: Span = field(default_factory=_default_span)
    tparams: list = field(default_factory=list)
    derives: list = field(default_factory=list)   # e.g. ['Debug', 'Clone', 'PartialEq']
    allows: list = field(default_factory=list)
    tuple: bool = False        # `struct Foo(A, B);` positional fields named "0", "1", ...
    visibility: str = "private"
    field_vis: dict = field(default_factory=dict)  # field name -> visibility (only non-private)
    unit: bool = False
    shared_fields: dict = field(default_factory=dict)  # field name -> lifetime parameter index


@dataclass
class EnumDecl:
    name: str
    variants: list             # list[(name, list[type] | None)]
    span: Span = field(default_factory=_default_span)
    tparams: list = field(default_factory=list)
    derives: list = field(default_factory=list)
    allows: list = field(default_factory=list)
    visibility: str = "private"
    variant_fields: dict = field(default_factory=dict)  # names for record variants
    default_variant: Optional[str] = None


@dataclass
class Attr:
    name: str
    args: list = field(default_factory=list)   # e.g. #[derive(Debug, Clone)] -> ['Debug', 'Clone']
    value: Optional[str] = None                # e.g. #[doc = "..."]
    span: Span = field(default_factory=_default_span)


@dataclass
class TraitDecl:
    name: str
    methods: list              # list[FnDecl] (bodies are None: signatures only)
    span: Span = field(default_factory=_default_span)
    allows: list = field(default_factory=list)
    assoc: list = field(default_factory=list)  # list[str], e.g. ['Item']
    visibility: str = "private"
    supertraits: list = field(default_factory=list)  # e.g. ['Display', 'Clone']
    tparams: list = field(default_factory=list)
    assoc_bounds: dict = field(default_factory=dict)


@dataclass
class ImplBlock:
    target: str
    methods: list              # list[FnDecl]
    span: Span = field(default_factory=_default_span)
    tparams: list = field(default_factory=list)
    args: list = field(default_factory=list)        # target type args, e.g. ['T']
    trait_name: Optional[str] = None                # `impl Trait for Type`
    allows: list = field(default_factory=list)
    assoc: dict = field(default_factory=dict)       # `type Item = ...;` -> {"Item": "i64"}
    trait_args: list = field(default_factory=list)  # `impl From<X> for Y` -> ['X']


@dataclass
class UseDecl:
    path: list                 # list[str], e.g. ['std', 'cmp', 'max']
    span: Span = field(default_factory=_default_span)
    alias: Optional[str] = None
    allows: list = field(default_factory=list)
    visibility: str = "private"   # `pub use` when not private
    absolute: bool = False


@dataclass
class ExternCrate:
    name: str
    alias: Optional[str] = None
    span: Span = field(default_factory=_default_span)
    allows: list = field(default_factory=list)
    visibility: str = "private"
    macro_use: bool = False


@dataclass
class MacroRules:
    name: str
    rules: list = field(default_factory=list)
    span: Optional[Span] = None
    attrs: list = field(default_factory=list)


@dataclass
class ConstDecl:
    name: str
    ty: str
    expr: object
    span: Span = field(default_factory=_default_span)
    allows: list = field(default_factory=list)
    visibility: str = "private"


@dataclass
class StaticDecl:
    name: str
    ty: str
    expr: object
    mutable: bool = False
    span: Span = field(default_factory=_default_span)
    allows: list = field(default_factory=list)
    visibility: str = "private"


@dataclass
class ModDecl:
    name: str
    items: Optional[list] = None   # None -> external `mod name;`
    span: Span = field(default_factory=_default_span)
    visibility: str = "private"
    source_path: Optional[str] = None
    macro_use: bool = False


@dataclass
class Program:
    items: list
    no_std: bool = False
