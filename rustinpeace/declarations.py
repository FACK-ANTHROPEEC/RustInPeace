"""Item namespaces, well-formed type annotations and finite-size checks."""
from __future__ import annotations

from . import ast_nodes as A
from . import types as ir
from .diagnostics import CompileError, Label


# Type arguments in the bundled subset, excluding lifetimes and allocators.
_BUILTINS = {
    "Cow": 1, "std::borrow::Cow": 1, "std::str::Bytes": 0,
    "String": 0, "OsString": 0, "File": 0, "Stdout": 0, "Stdin": 0, "Stderr": 0,
    "Path": 0, "PathBuf": 0, "OsStr": 0,
    "std::path::Path": 0, "std::path::PathBuf": 0, "std::ffi::OsStr": 0, "std::ffi::OsString": 0,
    "Formatter": 0, "fmt::Error": 0,
    "StdinLock": 0, "Cursor": 1, "io::Cursor": 1,
    "io::Stdout": 0, "io::Stdin": 0, "io::Stderr": 0, "io::Error": 0, "Error": 0,
    "std::io::Error": 0, "std::fs::File": 0, "BufReader": 1, "io::BufReader": 1,
    "Box": 1, "Option": 1, "Result": 2, "Vec": 1, "VecDeque": 1, "HashSet": 1, "HashMap": 2,
    "BTreeMap": 2, "Once": 1, "Peekable": 1, "Fuse": 1, "IntoIter": 1, "Iter": 1, "Chars": 0,
    "Args": 0, "ArgsOs": 0, "Range": 1, "RangeInclusive": 1,
    "std::vec::Vec": 1, "std::string::String": 0, "std::boxed::Box": 1,
    "std::collections::VecDeque": 1, "std::collections::vec_deque::VecDeque": 1,
    "std::collections::HashMap": 2, "std::collections::BTreeMap": 2,
    "std::collections::HashSet": 1, "std::option::Option": 1, "std::result::Result": 2,
}


def _record_fields(item):
    if isinstance(item, A.StructDecl):
        yield from (ty for _, ty in item.fields)
    else:
        for _, fields in item.variants:
            yield from fields or ()


def _unique(names, span, code="E0428"):
    seen = set()
    for name in names:
        if name in seen:
            title = {"E0124": f"field `{name}` is already declared",
                     "E0415": f"identifier `{name}` is bound more than once in this parameter list"}
            raise CompileError(title.get(code, f"the name `{name}` is defined multiple times"),
                               code=code, span=span)
        seen.add(name)


class Declarations:
    """Collect type names before inspecting any signature, including forward uses."""

    def __init__(self, program):
        self.items = program.items
        self.nominal = {it.name: it for it in self.items if isinstance(it, (A.StructDecl, A.EnumDecl))}
        self.arity = dict(_BUILTINS)
        self.arity.update({k: len(v.tparams) for k, v in self.nominal.items()})
        self.arity.update({it.alias: self.arity[it.path[-1]] for it in self.items
                           if isinstance(it, A.UseDecl) and it.alias and it.path[-1] in self.arity})
        self.types = {}

    def validate(self, text, span, params=(), *, signature=False, sized=False,
                 qualified_projections=False):
        if not text:
            return
        try:
            ty = ir.parse_type(text, type_params=set(params))
        except ValueError:
            # The checker also uses internal closure and projection spellings.
            # Leave diagnostics for those to the corresponding resolver.
            return
        if sized and (isinstance(ty, ir.SliceType) or ty == ir.PrimType("str")):
            raise CompileError(f"the size for values of type `{ty}` cannot be known at compilation time",
                               code="E0277", span=span, help=f"consider borrowing the value as `&{ty}`")
        pending = [ty]
        while pending:
            part = pending.pop()
            if signature and isinstance(part, ir.WildcardType):
                raise CompileError("the placeholder `_` is not allowed in item signatures",
                                   code="E0121", span=span)
            if isinstance(part, ir.AssocType) and part.trait is not None:
                # Bound selection and associated type substitution run in the
                # generic function pass. Other contexts have no such pass yet.
                if not qualified_projections or not isinstance(part.base, ir.ParamType):
                    raise CompileError("qualified projections require a generic function signature",
                                       span=span)
            if isinstance(part, ir.NamedType):
                name = part.name
                if name.startswith("dyn "):
                    continue  # trait resolution checks dyn compatibility separately
                if name in ir.PRIM_NAMES and part.args:
                    raise CompileError(f"type arguments are not allowed on builtin type `{name}`",
                                       code="E0109", span=span)
                if name in params:
                    continue
                if name not in self.arity:
                    raise CompileError(f"cannot find type `{name}` in this scope",
                                       code="E0425", span=span)
                n = self.arity[name]
                if n != len(part.args):
                    raise CompileError(f"`{name}` takes {n} generic arguments but {len(part.args)} were supplied",
                                       code="E0107", span=span,
                                       labels=[Label(span, f"expected {n} generic arguments", True)])
            pending.extend(reversed(ir.children(part)))
        return ty

    def _signature(self, fn, outer):
        params = outer | {p.name for p in fn.tparams}
        _unique((p.name for p in fn.params if p.name != "_"), fn.span, "E0415")
        for tp in fn.tparams:
            if tp.maybe_unsized and (fn.ret == tp.name or any(p.ty == tp.name for p in fn.params)):
                raise CompileError(f"the size for values of type `{tp.name}` cannot be known at compilation time",
                                   code="E0277", span=tp.span, help="use a reference or remove `?Sized`")
        for p in fn.params:
            self.validate(p.ty, p.span, params, signature=True, sized=True, qualified_projections=True)
        self.validate(fn.ret, fn.span, params, signature=True, sized=True, qualified_projections=True)

    def _record(self, item):
        if isinstance(item, A.StructDecl):
            _unique((k for k, _ in item.fields), item.span, "E0124")
        else:
            _unique((k for k, _ in item.variants), item.span)
            for names in item.variant_fields.values():
                _unique(names, item.span, "E0124")
        self._check_regions(item)
        self._check_params(item)

    def _check_regions(self, item):
        for label, span in getattr(item, "field_regions", ()):
            if not label:
                raise CompileError("missing lifetime specifier", code="E0106", span=span,
                                   help="declare a lifetime parameter and name it on the reference")
            if label != "'static" and label not in item.lifetime_params:
                raise CompileError(f"use of undeclared lifetime name `{label}`", code="E0261", span=span)

    def _check_alias(self, item):
        self._check_regions(item)
        _unique((p.name for p in item.tparams), item.span, "E0403")
        names = {p.name for p in item.tparams}
        ty = self.validate(item.ty, item.span, names, signature=True)
        if ty is None:
            return
        pending = [ty]
        while pending:
            t = pending.pop()
            if isinstance(t, ir.ParamType):
                names.discard(t.name)
            pending.extend(ir.children(t))
        for p in item.tparams:
            if p.name in names:
                raise CompileError(f"type parameter `{p.name}` is never used",
                                   code="E0091", span=p.span)

    def _check_params(self, item):
        names = {p.name for p in item.tparams}
        params = names | {"Self"}
        fields = [self.validate(t, item.span, params, signature=True) for t in _record_fields(item)]
        self.types[item.name] = [t for t in fields if t is not None]
        used, direct = set(), set()
        pending = [(ty, False) for ty in self.types[item.name]]
        while pending:
            ty, recursive = pending.pop()
            if isinstance(ty, ir.ParamType):
                used.add(ty.name)
                if not recursive:
                    direct.add(ty.name)
            recursive |= isinstance(ty, ir.NamedType) and ty.name == item.name
            pending.extend((sub, recursive) for sub in ir.children(ty))
        for param in item.tparams:
            if param.name not in used:
                raise CompileError(f"type parameter `{param.name}` is never used",
                                   code="E0392", span=param.span or item.span)
            if param.name not in direct:
                raise CompileError(f"type parameter `{param.name}` is only used recursively",
                                   span=param.span or item.span)

    def check(self, errors):
        types, values = set(), set()
        for it in self.items:
            try:
                is_record = isinstance(it, (A.StructDecl, A.EnumDecl))
                if is_record or isinstance(it, (A.TraitDecl, A.TypeAlias)):
                    if it.name in types:
                        raise CompileError(f"the name `{it.name}` is defined multiple times",
                                           code="E0428", span=it.span)
                    types.add(it.name)
                if (isinstance(it, (A.FnDecl, A.ConstDecl, A.StaticDecl)) or
                        isinstance(it, A.StructDecl) and (it.unit or it.tuple)):
                    if it.name in values:
                        raise CompileError(f"the name `{it.name}` is defined multiple times",
                                           code="E0428", span=it.span)
                    values.add(it.name)
                if isinstance(it, A.FnDecl):
                    self._signature(it, set())
                elif is_record:
                    self._record(it)
                elif isinstance(it, A.TypeAlias):
                    self._check_alias(it)
                elif isinstance(it, (A.ImplBlock, A.TraitDecl)):
                    params = {"Self"} | {p.name for p in getattr(it, "tparams", [])}
                    for method in it.methods:
                        self._signature(method, params)
                elif isinstance(it, (A.ConstDecl, A.StaticDecl)):
                    self.validate(it.ty, it.span, signature=True)
            except CompileError as exc:
                errors.append(exc)
        self._check_layouts(errors)

    def _check_layouts(self, errors):
        """Compute which parameters contribute inline storage, then find cycles.

        `Wrapper<T>(T)` stores T inline. `Wrapper<T>(Box<T>)` does not. Propagate
        these facts to a fixed point without ever instantiating recursive types.
        """
        inline = {name: set() for name in self.types}
        edges = {name: set() for name in self.types}
        changed = True
        while changed:
            changed = False
            for name, fields in self.types.items():
                params = {p.name: i for i, p in enumerate(self.nominal[name].tparams)}
                pending = list(fields)
                while pending:
                    t = pending.pop()
                    if isinstance(t, ir.ParamType):
                        if t.name == "Self":
                            edges[name].add(name)
                        elif t.name in params and params[t.name] not in inline[name]:
                            inline[name].add(params[t.name])
                            changed = True
                    elif isinstance(t, (ir.ArrayType, ir.TupleType)):
                        pending.extend(ir.children(t))
                    elif isinstance(t, ir.NamedType) and t.name in inline:
                        edges[name].add(t.name)
                        pending.extend(t.args[i] for i in inline[t.name] if i < len(t.args))
                    elif isinstance(t, ir.NamedType) and t.name in ("Option", "Result"):
                        pending.extend(t.args)
        done = set()
        for root in edges:
            active = {}
            stack = [(root, False)]
            while stack:
                name, leaving = stack.pop()
                if leaving:
                    done.add(name)
                    active.pop(name)
                elif name in active:
                    cycle = list(active)[active[name]:] + [name]
                    errors.append(CompileError(
                        f"recursive type `{name}` has infinite size", code="E0072",
                        span=self.nominal[name].span, note=" -> ".join(cycle),
                        help="put a field behind a reference or a Box to break the cycle"))
                elif name not in done:
                    active[name] = len(active)
                    stack.append((name, True))
                    stack.extend((other, False) for other in sorted(edges[name], reverse=True))
