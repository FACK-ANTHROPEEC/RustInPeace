"""Type and ownership checking for a flattened program.

Checker composes the item, statement, expression and library mixins. Its
driver collects declarations, validates signatures and checks function
bodies. The type helpers remain re-exported for backends and callers.

Ownership is checked on structured control flow. `places` computes projected
accesses and backwards liveness, `flow` joins initialization and move facts,
and `checker_loans` propagates reference origins through values and calls.
This is an approximation of regions over the checked syntax tree. The CFG
exported by the HIR is a separate view for inspection and analysis.
"""
from .checker_types import (  # re-exported for codegen and callers
    BUILTIN_BOUNDS, COPY_PRIMS, Borrow, FnInfo, InferCtx, Var, _py_ident, array_parts, base, compat,
    count_placeholders, fn_type_parts, is_array, is_copy, is_fn_type, is_infer_var, is_tuple,
    mentions_typevar, norm_unknown, parse_format, slice_elem, split_args, subst_assoc, subst_type,
    trait_attr, tuple_elems, type_head, unknown,
)
from .diagnostics import CompileError, Label, Warning, name_hint
from collections import ChainMap
import re as _re
from .types import strip_all_refs, unwrap_generic
from .checker_borrow import BorrowMixin
from .checker_call import CallMixin
from .checker_collections import CollectionMixin
from .checker_closures import ClosureMixin
from .checker_collect import CollectMixin
from .declarations import Declarations
from .drop_glue import DropGlue
from .aliases import Aliases
from .checker_expr import ExprMixin
from .checker_generics import GenericMixin
from .checker_iter import IteratorMixin
from .checker_io import IoMixin
from .checker_pattern import PatternMixin
from .checker_stmt import StmtMixin
from .checker_values import ValueMixin


class Checker(CollectMixin, GenericMixin, BorrowMixin, PatternMixin, StmtMixin,
              ExprMixin, ClosureMixin, IteratorMixin, CollectionMixin, ValueMixin, IoMixin, CallMixin):
    def __init__(self, program, require_main=True, *, tests=()):
        self.program = program
        self.require_main = require_main
        self.tests = tests
        self.errors = []       # accumulated CompileErrors (checker keeps going)
        self.warnings = []     # lint warnings (unused vars, dead code, ...)
        self.fn_vars = {}      # id(Var) -> (name, Var, span) for bindings in the current fn
        self.cur_allows = {}  # resolved lint levels for the current fn
        self.use_decls = []    # (module, local, path, span, allows)
        self.module_imports = {}
        self.block_imports = ()  # active lexical import keys, innermost first
        self.module_import_uses = {}
        self.referenced = set()  # fns referenced by other fns (dead_code lint)
        self._warned = set()
        self.fns = {}          # name -> FnInfo
        self.methods = {}      # (target, name) -> FnInfo
        self.assoc = {}        # (target, name) -> FnInfo
        self.structs = {}      # name -> [(field, type)]
        self.unit_structs = set()
        self.variant_fields = {}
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
        self.impl_patterns = {}    # (trait, target head) -> (type pattern, impl parameters)
        self.trait_impl_assoc = {} # (trait name, target type) -> {assoc name: concrete type}
        self.iter_items = {}       # type name -> Item type for `impl Iterator for Type`
        self.from_iter_impls = {   # (target_head, elem_type_or_None) -> runtime helper
            ("Vec", None): "_rp_collect",
            ("VecDeque", None): "_RpDeque",
            ("String", "char"): "_rp_collect_string",
            ("String", "String"): "_rp_collect_string",
            ("String", "str"): "_rp_collect_string",
            ("HashMap", None): "_rp_collect_map",
            ("BTreeMap", None): "_rp_collect_btree",
            ("HashSet", None): "_rp_collect_set",
        }
        self.trait_impls = {}      # trait -> {target type: {method name: FnInfo}}
        self.from_impls = {}       # (src type, dst type) -> FnInfo for `impl From<Src> for Dst`
        self.consts = {}           # const name -> (type, evaluated value)
        self.statics = {}          # static name -> (type, mutable, expr, span)
        self.cur_tbounds = {}      # type param name -> [bound] in the fn being checked
        self.cur_ret = None        # resolved return type of the fn being checked
        self.fn_info = None
        self.scopes = []
        self.borrows = []
        self.unsafe_depth = 0
        self.loop_second_pass = False
        self.loop_stack = []
        self.flow_reachable = True
        self.borrow_target = None
        self.closure_outer = []     # resolved accesses in each enclosing closure
        self.infer = InferCtx()
        self.closure_params = set()
        self.literal_defaults = []
        self.closure_ops = []

    def check(self):
        self.aliases = Aliases(self.program).resolve()
        self._collect_traits_guarded()
        self._collect_consts()
        self._normalize_types()
        self.declarations = Declarations(self.program)
        self.declarations.check(self.errors)
        self.drop_check = DropGlue(self.program)
        self.collect()
        self._check_initializers()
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
        if self.require_main and "main" in self.fns:
            self._check_entry(self.fns["main"])
        for test in self.tests:
            self.referenced.add(test.symbol)
            if test.symbol in self.fns:
                self._check_entry(self.fns[test.symbol], test=True)
        self.cur_module = ()
        self._warn_unused_imports()
        self._warn_dead_code()
        return self

    def _check_entry(self, fn, *, test=False):
        if fn.tparams:
            self.errors.append(CompileError(
                "functions used as tests cannot have type parameters" if test else
                "`main` function is not allowed to have generic parameters",
                code=None if test else "E0131", span=fn.span))
        if fn.params:
            self.errors.append(CompileError(
                "functions used as tests can not have any arguments" if test else
                "`main` function has wrong type",
                code=None if test else "E0580", span=fn.span,
                help="read command line arguments with `std::env::args()`" if not test else None))
        # The supported Termination implementations recurse into Result::Ok.
        ret = fn.ret
        while True:
            head, args = type_head(ret)
            if head != "Result" or not args or len(args) != 2:
                break
            ret = args[0]
        if ret not in ("()", "!"):
            self.errors.append(CompileError(
                f"the trait bound `{ret}: Termination` is not satisfied",
                code="E0277", span=fn.span,
                help="use `()` or `Result<(), E>` for the return type"))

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
        while (inner := unwrap_generic(t, "Box")) is not None:
            t = strip_all_refs(inner)
        if t.startswith("dyn "):
            return t[4:].split("+")[0].strip()
        return None

    def _validate_dyn_name(self, name, span=None):
        if name not in self.traits:
            raise CompileError(
                f"cannot find trait `{name}` in this scope", code="E0405", span=span,
                labels=[Label(span, "not found in this scope", True)] if span is not None else None)
        self._trait_bindings(name, (), span)
        assoc = self.trait_assoc.get(name) or []
        if assoc:
            raise CompileError(
                f"the value of the associated type `{assoc[0]}` in `{name}` must be specified",
                code="E0191", span=span,
                labels=[Label(span, f"the value of the associated type `{assoc[0]}` in `{name}` must be specified", True)] if span is not None else None)
        for mname, tm in self.traits[name].items():
            if tm.tparams:
                raise CompileError(f"the trait `{name}` is not dyn compatible", code="E0038", span=span,
                                   note=f"method `{mname}` has generic type parameters")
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
            while (inner := unwrap_generic(a, "Box")) is not None:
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
            if eh in ("Vec", "VecDeque", "Box", "Option", "Result", "HashSet", "BTreeMap", "HashMap", "Iter"):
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
        out = {}
        for directive in allows or []:
            level, category = directive if isinstance(directive, tuple) else ("allow", directive)
            if category in ("warnings", "all"):
                category = "*"
            for name in self.UNUSED_GROUPS.get(category, (category,)):
                if out.get(name, out.get("*")) != "forbid":
                    out[name] = level
        return out

    def bind_var(self, name, ty, mutable=False, span=None):
        v = Var(ty, mutable=mutable, span=span)
        if name and name != "self":
            self.fn_vars[id(v)] = (name, v, span)
        return v

    def _lint_level(self, category, allows=None, default="warn"):
        levels = self.cur_allows if allows is None else self.expand_allows(allows)
        return levels.get(category, levels.get("*", default) if default == "warn" else default)

    def warn(self, category, title, span, label="", note=None, help=None, allows=None):
        level = self._lint_level(category, allows)
        if level == "allow":
            return
        key = (category, getattr(span, "file", ""), getattr(span, "line", 0),
               getattr(span, "col", 0), title)
        if key in self._warned:
            return
        self._warned.add(key)
        labels = None
        if span is not None:
            labels = [Label(span, label, True)]
        if level in ("deny", "forbid"):
            self.errors.append(CompileError(title, span=span, labels=labels,
                                            note=f"`{category}` lint level is `{level}`", help=help))
        else:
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

    @property
    def uses(self):
        imports = self.module_imports.setdefault(self.cur_module, {})
        if not self.block_imports:
            return imports
        return ChainMap(*(self.module_imports[k] for k in self.block_imports), imports)

    def mark_imports(self, *names):
        # Charge each use to its defining scope, even when an identically
        # named import exists in a parent or sibling block.
        for name in names:
            for key in (*self.block_imports, self.cur_module):
                if name in self.module_imports.get(key, ()):
                    self.module_import_uses.setdefault(key, set()).add(name)
                    break

    def _warn_unused_imports(self):
        for module, local, path, span, allows in self.use_decls:
            if local in self.module_import_uses.get(module, ()) or local.startswith("_"):
                continue
            self.warn("unused_imports", f"unused import: `{'::'.join(path)}`", span,
                      label="unused import", allows=allows)

    def _warn_dead_code(self):
        for name, fn in self.fns.items():
            if (name == "main" or name.startswith("_") or name in self.referenced
                    or (not self.require_main and getattr(fn, "visibility", None) == "pub")):
                continue
            self.warn("dead_code", f"function `{name}` is never used",
                      getattr(fn, "span", None), label="never used",
                      allows=getattr(fn, "allows", None))

    def type_mismatch(self, expected, found, span, title="mismatched types"):
        raise CompileError(
            title, code="E0308",
            labels=[Label(span, f"expected `{expected}`, found `{found}`", True)])

    def no_method(self, name, ty, span):
        head, _ = type_head(strip_all_refs(ty))
        candidates = (method for target, method in self.methods if target == head)
        raise CompileError(
            f"no method named `{name}` found for type `{ty}` in the current scope",
            code="E0599", span=span, help=name_hint(name, candidates))

    def build_hir(self):
        """Lower this finished Checker state into an immutable typed `HirProgram`."""
        from .hir import lower_to_hir
        return lower_to_hir(self)

    def build_trait_resolver(self):
        """Build a unified `TraitResolver` from this Checker's impl/trait tables."""
        from .trait_resolve import TraitResolver
        return TraitResolver.from_checker(self)
