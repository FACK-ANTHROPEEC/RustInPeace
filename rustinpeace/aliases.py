"""Resolve free type aliases after module lookup, before constant evaluation.

Aliases do not introduce a new runtime type. Expand their definitions once,
substitute type arguments structurally, and rewrite only type positions and
qualified owners. Keep the value namespace (including tuple constructors)
independent. Unresolved array lengths keep their source keys until const eval.
"""
from dataclasses import fields, is_dataclass

from . import ast_nodes as A
from . import types as ir
from .checker_types import STANDARD_TYPES, _format_compact, fn_bound_type, is_fn_bound, type_head
from .diagnostics import CompileError


class Aliases:
    def __init__(self, program):
        self.items = program.items
        self.decls = {item.name: item for item in self.items if isinstance(item, A.TypeAlias)}
        self.resolved = {}
        self.active = []
        self.regions = {}

    def _regions(self, text, args, existing):
        head, _ = type_head(text)
        if head not in self.regions:
            return existing
        names = self.decls[head].lifetime_order
        mapping = {name: args[i] if i < len(args) else "" for i, name in enumerate(names)}
        return tuple(mapping.get(k, k) for k in self.regions[head]) + existing

    def _signature(self, fn):
        if not hasattr(fn.body, "borrow_signature"):
            return
        for param in fn.params:
            param.regions = self._regions(param.ty, param.lifetime_args, param.regions)
        output = self._regions(fn.ret, fn.body.output_lifetimes, fn.body.borrow_signature[1])
        fn.body.borrow_signature = tuple(p.regions for p in fn.params), output

    @staticmethod
    def _bounded(ty, span):
        # A chain of Pair<T> = (T,T) can expand exponentially even with
        # acyclic aliases. Bound work before formatting the expanded tree.
        stack = [ty]
        for _ in range(16384):
            if not stack:
                return ty
            stack.extend(ir.children(stack.pop()))
        raise CompileError("type alias expands to an excessively large type", span=span)

    def _definition(self, name):
        if name in self.resolved:
            return self.resolved[name]
        item = self.decls[name]
        if name in self.active:
            cycle = self.active[self.active.index(name):] + [name]
            raise CompileError(f"cycle detected when expanding type alias `{name}`",
                               code="E0391", span=item.span, note=" -> ".join(cycle),
                               help="break the cycle with a named struct or enum")
        if len(self.active) >= 100:
            raise CompileError("recursion limit reached while expanding type aliases", span=item.span)
        self.active.append(name)
        try:
            params = {p.name for p in item.tparams}
            body = self._parse(item.ty, item.span, params)
            self.regions[name] = self._regions(item.ty, getattr(item, "lifetime_args", ()),
                                               tuple(k for k, _ in getattr(item, "field_regions", ())))
            self.resolved[name] = body
            return body
        finally:
            self.active.pop()

    def _expand(self, ty, span):
        def visit(t):
            return self._expand(t, span)

        if isinstance(ty, ir.NamedType):
            args = tuple(visit(a) for a in ty.args)
            if ty.name in self.decls:
                item = self.decls[ty.name]
                if len(args) != len(item.tparams):
                    raise CompileError(f"type alias `{ty.name}` takes {len(item.tparams)} generic "
                                       f"arguments but {len(args)} were supplied", code="E0107", span=span)
                body = self._definition(ty.name)
                result = ir.subst_type_params(body, {p.name: a for p, a in zip(item.tparams, args)})
                return self._bounded(result, span)
            return ir.NamedType(STANDARD_TYPES.get(ty.name, ty.name), args)
        return ir.map_children(ty, visit)

    def _parse(self, text, span, params):
        try:
            parsed = ir.parse_type(text, type_params=params)
        except ValueError as exc:
            raise CompileError(f"cannot expand type `{text}`", span=span) from exc
        return self._expand(parsed, span)

    def _owner(self, head, args, params, span, *, infer=True):
        if head in params or head not in self.decls:
            return head, args
        if infer and not args:
            args = ["_"] * len(self.decls[head].tparams)
        actual = tuple(ir.parse_type(t, type_params=params) for t in args or ())
        ty = self._expand(ir.NamedType(head, actual), span)
        return type_head(_format_compact(ty))

    def _rewrite(self, node, params=frozenset()):
        if isinstance(node, (list, tuple, dict)):
            for child in node.values() if isinstance(node, dict) else node:
                self._rewrite(child, params)
            return
        if not is_dataclass(node) or isinstance(node, A.Span):
            return
        params = params | {p.name for p in getattr(node, "tparams", ())}

        def expand(text):
            if not text or text in ("self", "Self"):
                return text
            return _format_compact(self._parse(text, node.span, params))

        def expand_bound(bound):
            if is_fn_bound(bound):
                return bound[:bound.index("(")] + expand(fn_bound_type(bound))[2:]
            return expand(bound) if "<" in bound else bound

        if isinstance(node, A.TypeAlias):
            node.ty = _format_compact(self._definition(node.name))
        elif isinstance(node, (A.Param, A.ClosureParam, A.Let, A.Cast, A.ConstDecl, A.StaticDecl)):
            node.ty = expand(node.ty)
        elif isinstance(node, A.FnDecl):
            self._signature(node)
            node.ret = expand(node.ret)
        elif isinstance(node, A.TypeParam):
            node.bounds = [expand_bound(b) for b in node.bounds]
            node.equalities = [(expand_bound(b), key, expand(t)) for b, key, t in node.equalities]
            node.predicates = {s: [expand_bound(b) for b in bs] for s, bs in node.predicates.items()}
        elif isinstance(node, A.TraitDecl):
            node.supertraits = [expand_bound(b) for b in node.supertraits]
            node.assoc_bounds = {k: [expand_bound(b) for b in bounds]
                                 for k, bounds in node.assoc_bounds.items()}
        elif isinstance(node, A.Closure):
            node.return_type = expand(node.return_type)
        elif isinstance(node, A.StructDecl):
            node.fields = [(name, expand(t)) for name, t in node.fields]
        elif isinstance(node, A.EnumDecl):
            node.variants = [(v, None if ts is None else [expand(t) for t in ts])
                             for v, ts in node.variants]
        elif isinstance(node, A.ImplBlock):
            head, args = self._owner(node.target, node.args, params, node.span, infer=False)
            node.target = head
            node.args = [expand(t) for t in args or ()]
            node.trait_args = [expand(t) for t in node.trait_args]
            node.assoc = {k: expand(v) for k, v in node.assoc.items()}
        if isinstance(node, (A.Path, A.StructLit, A.Ident, A.MethodCall)) and node.turbofish:
            node.turbofish = [expand(t) for t in node.turbofish]
        if isinstance(node, A.Path):
            if node.owner_args:
                node.owner_args = [expand(t) for t in node.owner_args]
            node.parts[0], node.owner_args = self._owner(
                node.parts[0], node.owner_args, params, node.span)
        elif isinstance(node, A.StructLit):
            name, sep, variant = node.name.partition("::")
            head, node.turbofish = self._owner(name, node.turbofish, params, node.span)
            node.name = head + sep + variant
        elif isinstance(node, A.PatPath):
            node.parts[0], _ = self._owner(node.parts[0], None, params, node.span)
        for f in fields(node):
            self._rewrite(getattr(node, f.name), params)
        self._rewrite(getattr(node, "array_lengths", None), params)

    def resolve(self):
        if self.decls:
            for name in self.decls:
                self._definition(name)
            for item in self.items:
                self._rewrite(item)
        return self.decls
