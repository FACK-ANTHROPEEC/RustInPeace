"""Type checker + (toy) borrow checker for rustinpeace (entry point).

The implementation is split by concern into mixins that all compose into
`Checker`:

    checker_types.py     pure type/format helpers, Var/FnInfo/Borrow records
    checker_collect.py   item collection: structs, enums, traits, impls, uses
    checker_borrow.py    moves, borrows, snapshots, NLL-lite last-use expiry
    checker_stmt.py      fns, blocks, statements, loops
    checker_pattern.py   pattern checking (let / for / match / if-let / while-let)
    checker_expr.py      expressions, macros, closures, control-flow exprs
    checker_call.py      calls, generic inference, methods, trait dispatch

This module owns only construction, the `check()` driver and small shared
error helpers. It also re-exports the helpers from `checker_types` so
`from .checker import base, parse_format, trait_attr` keeps working.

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
from .checker_types import (  # re-exported for codegen and callers
    BUILTIN_BOUNDS, COPY_PRIMS, Borrow, FnInfo, Var, _py_ident, base, compat,
    count_placeholders, fn_type_parts, is_copy, is_fn_type, is_tuple, mentions_typevar,
    norm_unknown, parse_format, split_args, subst_type, trait_attr, tuple_elems,
    type_head, unknown,
)
from .diagnostics import CompileError, Label
from .checker_borrow import BorrowMixin
from .checker_call import CallMixin
from .checker_collect import CollectMixin
from .checker_expr import ExprMixin
from .checker_pattern import PatternMixin
from .checker_stmt import StmtMixin


class Checker(CollectMixin, BorrowMixin, PatternMixin, StmtMixin, ExprMixin, CallMixin):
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

    def lookup(self, name):
        for scope in reversed(self.scopes):
            if name in scope:
                return scope[name]
        return None

    def type_mismatch(self, expected, found, span, title="mismatched types"):
        raise CompileError(
            title, code="E0308",
            labels=[Label(span, f"expected `{expected}`, found `{found}`", True)])

    def no_method(self, name, ty, span):
        raise CompileError(
            f"no method named `{name}` found for type `{ty}` in the current scope",
            code="E0599", span=span)
