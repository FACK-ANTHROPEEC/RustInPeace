"""Typed std::cmp items shared by imports, ordering methods and callbacks."""
from . import ast_nodes as A
from .checker_types import base, compat, fn_type_parts, is_fn_type
from .diagnostics import CompileError
from .types import strip_all_refs

VARIANTS = ("Less", "Equal", "Greater")
ORDERING_METHODS = ("cmp", "partial_cmp", "sort_by", "sort_unstable_by", "min_by", "max_by",
                    "binary_search_by")
SEARCH_METHODS = ("binary_search", "binary_search_by", "binary_search_by_key", "partition_point",
                  "is_sorted", "is_sorted_by", "is_sorted_by_key")
PREDICATES = {"is_eq": "==", "is_ne": "!=", "is_lt": "<", "is_le": "<=",
              "is_gt": ">", "is_ge": ">="}


class ComparisonLibrary:
    """Provide ordinary nominal declarations on demand, scoped like use items.

    Matching, field access, exhaustiveness, derives and moves all go through
    the same code as for a user-defined enum or generic tuple struct.
    """

    def __init__(self, occupied):
        self.occupied = set(occupied)
        self.items = {}

    def require(self, name):
        if name in self.items:
            return self.items[name].name
        # Keep the type outside the implicit prelude. Just calling .cmp()
        # does not import std::cmp::Ordering into every module in the crate.
        symbol = "_rpstd_" + name
        while symbol in self.occupied:
            symbol = "_rpstd_" + symbol
        derives = ["Debug", "Copy", "Clone", "PartialEq", "Eq", "PartialOrd", "Ord", "Hash"]
        if name == "Ordering":
            item = A.EnumDecl(symbol, [(v, None) for v in VARIANTS], derives=derives, visibility="pub")
        else:
            item = A.StructDecl(symbol, [("0", "T")], tparams=[A.TypeParam("T")],
                                tuple=True, derives=derives + ["Default"], visibility="pub",
                                field_vis={"0": "pub"})
            item.reverse_order = True
        item._rp_orig_name = name
        self.items[name] = item
        return symbol

    def resolve(self, module, parts):
        if parts[:2] in (["std", "cmp"], ["core", "cmp"]):
            rest = parts[2:]
        elif parts[0] in module.cmp_modules:
            rest = parts[1:]
        else:
            return None
        if rest and rest[0] in ("Ordering", "Reverse"):
            return [self.require(rest[0]), *rest[1:]]
        if rest in (["min"], ["max"]):
            return ["std", "cmp", *rest]
        return None

    def bind(self, module, use):
        parts = list(use.path)
        alias = use.alias or parts[-1]
        if parts[:2] in (["std", "cmp"], ["core", "cmp"]) and parts[2:] in ([], ["self"]):
            module.cmp_modules.add(use.alias or "cmp")
            return True
        if parts in (["std", "cmp", "*"], ["core", "cmp", "*"]):
            for name in ("Ordering", "Reverse"):
                module.visible.setdefault(name, self.require(name))
            for name in ("min", "max"):
                module.keep_uses.append(A.UseDecl(["std", "cmp", name], span=use.span,
                                                  allows=["unused_imports"]))
            return True
        target = self.resolve(module, parts)
        if target is None and len(parts) == 2 and "Ordering" in self.items:
            if module.visible.get(parts[0]) == self.items["Ordering"].name:
                target = [self.items["Ordering"].name, parts[1]]
        if not target:
            return False
        if len(target) == 1:
            module.visible[alias] = target[0]
            return True
        if len(target) == 2 and target[0] == self.require("Ordering"):
            if target[1] == "*":
                module.variant_paths.update({v: [target[0], v] for v in VARIANTS})
                return True
            if target[1] in VARIANTS:
                module.variant_paths[alias] = target
                return True
        return False


def check_comparator(checker, expr, elem):
    checker._arity(1, expr.args, expr, f"method `{expr.name}`")
    callback = expr.args[0]
    boolean = expr.name == "is_sorted_by"
    order = "bool" if boolean else checker.program.ordering_type
    shared = "&" + checker.resolve_ty(elem)
    expected = f"fn({shared},{shared})->{order}"
    if (not boolean and isinstance(callback, A.Path) and len(callback.parts) == 2
            and callback.parts[1] == "cmp" and callback.parts[0] in ("Ord", elem)):
        checker.require_bound(elem, "Ord", callback.span)
        callback.order_callback = True
        callback.ty = expected
        expr.call_kind = "builtin"
        return
    ty = checker.check_expr(callback, hint=expected)
    if not is_fn_type(ty):
        raise CompileError(f"expected a comparator, found `{ty}`", code="E0277", span=callback.span)
    params, result = fn_type_parts(ty)
    if len(params) != 2:
        raise CompileError("expected a comparator with two arguments", code="E0593", span=callback.span)
    if not all(compat(shared, p) and p.startswith("&") for p in params):
        raise CompileError(f"expected `{expected}`, found `{ty}`", code="E0631", span=callback.span)
    if result not in (order, "!"):
        checker.type_mismatch(order, result, callback.span)
    checker.move_if_needed(callback)
    expr.call_kind = "builtin"


def check_search(checker, expr, elem):
    """Type shared slice searches, including the key and predicate callbacks."""
    name = expr.name
    args = expr.args
    elem = checker.resolve_ty(elem)
    expr.call_kind = "builtin"
    if name == "is_sorted":
        checker._arity(0, args, expr, "method `is_sorted`")
        checker.require_bound(elem, "PartialOrd", expr.span)
        return "bool"
    if name == "is_sorted_by":
        check_comparator(checker, expr, elem)
        return "bool"
    if name in ("binary_search_by", "partition_point", "is_sorted_by_key"):
        fn, ret = checker._adapter_closure_arg(expr, "&" + elem, name)
        checker.move_if_needed(fn)
        if name == "is_sorted_by_key":
            checker.require_bound(ret, "PartialOrd", fn.span)
            return "bool"
        want = "bool" if name == "partition_point" else checker.program.ordering_type
        if ret not in (want, "!"):
            checker.type_mismatch(want, ret, fn.span)
        if name == "partition_point":
            return "usize"
    else:
        by_key = name == "binary_search_by_key"
        checker._arity(2 if by_key else 1, args, expr, f"method `{name}`")
        key = checker.check_expr(args[0], hint=None if by_key else "&" + elem)
        if by_key:
            found = checker.check_expr(args[1], hint=f"fn(&{elem})->{base(key)}")
            if not is_fn_type(found):
                raise CompileError("expected a key function", code="E0277", span=args[1].span)
            params, elem = fn_type_parts(found)
            if len(params) != 1:
                raise CompileError("expected one argument", code="E0593", span=args[1].span)
            checker.move_if_needed(args[1])
        checker._check_ref_shape("&" + elem, key, args[0])
        if not compat(elem, base(key)):
            checker.type_mismatch("&" + elem, key, args[0].span)
        checker.unify_ty(elem, base(key))
        checker.require_bound(elem, "Ord", args[0].span)
    return "Result<usize,usize>"


def check_ordering(checker, e, rt):
    order = getattr(checker.program, "ordering_type", None)
    if not order:
        return None
    name = e.name
    if name in ("cmp", "partial_cmp"):
        checker._arity(1, e.args, e, f"method `{name}`")
        partial = name == "partial_cmp"
        checker.require_bound(rt, "PartialOrd" if partial else "Ord", e.span, code="E0599")
        other = e.args[0]
        expected = "&" + rt
        actual = checker.check_expr(other, hint=expected)
        checker._check_ref_shape(expected, actual, other)
        inner = strip_all_refs(actual)
        if not compat(rt, inner) or (rt == "String" and inner == "str"):
            checker.type_mismatch(expected, actual, other.span)
        if rt != inner:
            checker.unify_ty(rt, inner)
        e.call_kind = "ordering"
        return f"Option<{order}>" if partial else order
    if rt != order:
        return None
    if name in PREDICATES or name == "reverse":
        checker._arity(0, e.args, e, f"method `{name}`")
        e.call_kind = "ordering"
        return order if name == "reverse" else "bool"
    if name in ("then", "then_with"):
        checker._arity(1, e.args, e, f"method `{name}`")
        arg = e.args[0]
        want = order if name == "then" else "fn()->" + order
        got = checker.check_expr(arg, hint=want)
        if got not in (want, "!", "fn()->!"):
            checker.type_mismatch(want, got, arg.span)
        checker.move_if_needed(arg)
        e.call_kind = "ordering"
        return order
    return None
