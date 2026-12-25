"""Type checker + borrow checker for rustinpeace (entry point).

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
    BUILTIN_BOUNDS, COPY_PRIMS, Borrow, FnInfo, InferCtx, Var, _py_ident, array_parts, base, compat,
    count_placeholders, fn_type_parts, is_array, is_copy, is_fn_type, is_infer_var, is_tuple,
    mentions_typevar, norm_unknown, parse_format, slice_elem, split_args, subst_assoc, subst_type,
    trait_attr, tuple_elems, type_head, unknown,
)
from .diagnostics import CompileError, Label, Warning
import re as _re
from .types import strip_all_refs, unwrap_generic
from .checker_borrow import BorrowMixin
from .checker_call import CallMixin
from .checker_collect import CollectMixin
from .checker_expr import ExprMixin
from .checker_pattern import PatternMixin
from .checker_stmt import StmtMixin


class Checker(CollectMixin, BorrowMixin, PatternMixin, StmtMixin, ExprMixin, CallMixin):
    def __init__(self, program, require_main=True):
        self.program = program
        self.require_main = require_main
        self.errors = []       # accumulated CompileErrors (checker keeps going)
        self.warnings = []     # lint warnings (unused vars, dead code, ...)
        self.fn_vars = {}      # id(Var) -> (name, Var, span) for bindings in the current fn
        self.cur_allows = set()  # expanded #[allow(...)] lints for the current fn
        self.use_decls = []    # (local, path, span, allows) for unused-import lints
        self.used_imports = set()
        self.referenced = set()  # fns referenced by other fns (dead_code lint)
        self._warned = set()
        self.fns = {}          # name -> FnInfo
        self.methods = {}      # (target, name) -> FnInfo
        self.assoc = {}        # (target, name) -> FnInfo
        self.structs = {}      # name -> [(field, type)]
        self.tuple_structs = {}  # name -> bool (positional tuple struct)
        self.enums = {}        # name -> {variant: [types] | None}
        self.struct_tparams = {}   # name -> list[TypeParam]
        self.enum_tparams = {}     # name -> list[TypeParam]
        self.struct_derives = {}   # name -> set of derives
        self.enum_derives = {}     # name -> set of derives
        self.struct_field_vis = {} # name -> {field: visibility}
        self.struct_module = {}    # name -> defining module path tuple
        self.struct_display = {}   # name -> original (unmangled) name
        self.cur_module = ()       # module path of the fn being checked
        self.traits = {}           # trait name -> {method name: FnInfo (signature)}
        self.trait_supertraits = {}  # trait name -> [supertrait names]
        self.trait_default_infos = []  # FnInfos for trait default method bodies
        self.trait_assoc = {}      # trait name -> [assoc type names]
        self.trait_impl_assoc = {} # (trait name, target type) -> {assoc name: concrete type}
        self.iter_items = {}       # type name -> Item type for `impl Iterator for Type`
        self.from_iter_impls = {   # (target_head, elem_type_or_None) -> runtime helper
            ("Vec", None): "_rp_collect",
            ("String", "char"): "_rp_collect_string",
            ("String", "String"): "_rp_collect_string",
            ("String", "str"): "_rp_collect_string",
            ("HashMap", None): "_rp_collect_map",
            ("BTreeMap", None): "_rp_collect_map",
            ("HashSet", None): "_rp_collect_set",
        }
        self.trait_impls = {}      # trait -> {target type: {method name: FnInfo}}
        self.from_impls = {}       # (src type, dst type) -> FnInfo for `impl From<Src> for Dst`
        self.uses = {}             # local name -> full path tuple (mini-std imports)
        self.consts = {}           # const name -> (type, evaluated value)
        self.statics = {}          # static name -> (type, mutable, expr, span)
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
        self.infer = InferCtx()

    def check(self):
        self._collect_traits_guarded()
        self._collect_consts()
        self._normalize_types()
        self.collect()
        self._check_statics()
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
        for fn in list(self.from_impls.values()):
            self._check_one(fn)
        for fn in list(self.trait_default_infos):
            self._check_one(fn)
        if self.require_main and "main" not in self.fns and not self.errors:
            self.errors.append(
                CompileError(
                    "`main` function not found in crate",
                    code="E0601",
                    note="a binary crate requires a top-level `fn main()` entry point",
                    help="add `fn main() { ... }` or instantiate `Checker(program, require_main=False)` for library snippets",
                )
            )
        self._warn_unused_imports()
        self._warn_dead_code()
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

    def fresh_infer(self):
        return self.infer.fresh()

    def resolve_ty(self, t):
        return self.infer.resolve(t)

    def unify_ty(self, a, b):
        return self.infer.unify(a, b)

    def _dyn_of(self, t):
        """Return the trait name if `t` is (behind refs/Box) `dyn Trait`."""
        t = strip_all_refs(t or "")
        while t.startswith("Box<") and t.endswith(">"):
            inner = unwrap_generic(t, "Box")
            if not inner:
                break
            t = strip_all_refs(inner)
        if t.startswith("dyn "):
            return t[4:].split("+")[0].strip()
        return None

    def _validate_dyn_name(self, name, span=None):
        if name not in self.traits:
            raise CompileError(
                f"cannot find trait `{name}` in this scope", code="E0405", span=span,
                labels=[Label(span, "not found in this scope", True)] if span is not None else None)
        assoc = self.trait_assoc.get(name) or []
        if assoc:
            raise CompileError(
                f"the value of the associated type `{assoc[0]}` in `{name}` must be specified",
                code="E0191", span=span,
                labels=[Label(span, f"the value of the associated type `{assoc[0]}` in `{name}` must be specified", True)] if span is not None else None)
        for mname, tm in self.traits[name].items():
            if "Self" in (tm.ret or "") or any("Self" in p.ty for p in tm.params):
                raise CompileError(
                    f"the trait `{name}` is not dyn compatible",
                    code="E0038", span=span,
                    labels=[Label(span, f"the trait `{name}` is not dyn compatible", True)] if span is not None else None,
                    note=f"method `{mname}` mentions `Self` in its signature; dyn dispatch needs a fixed return/parameter type")

    def _validate_dyn_in_type(self, t, span=None):
        if not t or "dyn " not in str(t):
            return
        for name in _re.findall(r"\bdyn\s+([A-Za-z_][A-Za-z0-9_:]*)", str(t)):
            self._validate_dyn_name(name.rstrip(":"), span)

    def _dyn_coerce(self, expected, actual, span=None):
        """Can `actual` coerce to the dyn-trait type `expected`?"""
        ename = self._dyn_of(expected)
        if ename is not None:
            self._validate_dyn_name(ename, span)
            aname = self._dyn_of(actual)
            if aname is not None:
                if aname == ename or self._trait_implies(aname, ename):
                    return True
                self._validate_dyn_name(aname, span)
                return False
            # concrete type behind refs/Box converts to dyn Trait if it implements it
            a = strip_all_refs(actual or "")
            while a.startswith("Box<") and a.endswith(">"):
                inner = unwrap_generic(a, "Box")
                if not inner:
                    break
                a = strip_all_refs(inner)
            if a.startswith("dyn "):
                aname = a[4:].split("+")[0].strip()
                return aname == ename or self._trait_implies(aname, ename)
            if not a or a == "?":
                return False
            return self.satisfies_bound(a, ename)
        # recursive structural coercion (Vec<Box<dyn T>> etc.)
        eh, eargs = type_head(expected or "")
        ah, aargs = type_head(actual or "")
        if eh and eh == ah and eargs is not None and aargs is not None and len(eargs) == len(aargs):
            if eh in ("Vec", "Box", "Option", "Result", "HashSet", "BTreeMap", "HashMap", "Iter"):
                return all((compat(ea, aa) or self._dyn_coerce(ea, aa, span))
                           for ea, aa in zip(eargs, aargs))
        return False

    def _dyn_method_lookup(self, trait_name, method_name):
        seen = set()
        stack = [trait_name]
        while stack:
            t = stack.pop()
            if t in seen:
                continue
            seen.add(t)
            if t in self.traits and method_name in self.traits[t]:
                return t, self.traits[t][method_name]
            stack.extend(self.trait_supertraits.get(t, []))
        return None

    def resolve_from_iter(self, target_ty, elem_ty):
        """Look up a `FromIterator<elem_ty>` implementation for `target_ty`."""
        t = base(target_ty)
        el = base(elem_ty)
        exact = self.from_iter_impls.get((t, el))
        if exact is not None:
            return exact
        head, _ = type_head(t)
        return self.from_iter_impls.get((head, None))

    # ------------------------------------------------------------- warnings
    UNUSED_GROUPS = {
        "unused": {"unused_variables", "unused_mut", "unused_imports", "dead_code",
                   "unused_assignments", "unreachable_code"},
        "unused_variables": {"unused_variables"},
    }

    def expand_allows(self, allows):
        out = set()
        for a in allows or []:
            if a in ("warnings", "all"):
                out.add("*")
            elif a in self.UNUSED_GROUPS:
                out |= self.UNUSED_GROUPS[a]
            else:
                out.add(a)
        return out

    def bind_var(self, name, ty, mutable=False, span=None):
        v = Var(ty, mutable=mutable, span=span)
        if name and name != "self":
            self.fn_vars[id(v)] = (name, v, span)
        return v

    def _lint_allowed(self, category, allows=None):
        s = self.cur_allows if allows is None else self.expand_allows(allows)
        return "*" in s or category in s

    def warn(self, category, title, span, label="", note=None, help=None, allows=None):
        if self._lint_allowed(category, allows):
            return
        key = (category, getattr(span, "line", 0), getattr(span, "col", 0), title)
        if key in self._warned:
            return
        self._warned.add(key)
        labels = None
        if span is not None:
            labels = [Label(span, label, True)]
        self.warnings.append(Warning(title, span=span, labels=labels, note=note, help=help))

    def emit_fn_warnings(self, fn):
        for _vid, (name, var, span) in list(self.fn_vars.items()):
            if not name or name.startswith("_") or name == "self":
                continue
            at = span or getattr(fn, "span", None)
            if not var.used:
                self.warn("unused_variables", f"unused variable: `{name}`", at,
                          label="unused variable",
                          help=f"if this is intentional, prefix it with an underscore: `_{name}`")
            elif var.mutable and not var.mut_used:
                self.warn("unused_mut", "variable does not need to be mutable", at,
                          label="not needed",
                          help=f"consider removing `mut`: `let {name} = ...`")

    def _warn_unused_imports(self):
        for local, path, span, allows in getattr(self, "use_decls", []):
            if local == "Vec":
                continue        # type import; usage is not tracked per-type
            if local in self.used_imports:
                continue
            self.warn("unused_imports", f"unused import: `{'::'.join(path)}`", span,
                      label="unused import", allows=allows)

    def _warn_dead_code(self):
        for name, fn in self.fns.items():
            if name == "main" or name.startswith("_") or name in self.referenced:
                continue
            self.warn("dead_code", f"function `{name}` is never used",
                      getattr(fn, "span", None), label="never used",
                      allows=getattr(fn, "allows", None))

    def type_mismatch(self, expected, found, span, title="mismatched types"):
        raise CompileError(
            title, code="E0308",
            labels=[Label(span, f"expected `{expected}`, found `{found}`", True)])

    def no_method(self, name, ty, span):
        raise CompileError(
            f"no method named `{name}` found for type `{ty}` in the current scope",
            code="E0599", span=span)

    def build_hir(self):
        """Lower this finished Checker state into an immutable typed `HirProgram`."""
        from .hir import lower_to_hir
        return lower_to_hir(self)

    def build_trait_resolver(self):
        """Build a unified `TraitResolver` from this Checker's impl/trait tables."""
        from .trait_resolve import TraitResolver
        return TraitResolver.from_checker(self)
