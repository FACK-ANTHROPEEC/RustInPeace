"""Generate type-directed destruction for standalone Python programs.

Locals drop in reverse binding order. Aggregate members drop in declaration
order, *after* the aggregate's own destructor. A reference is never an owned
field, even when its Python representation is identical to the referent.
"""
from . import ast_nodes as A
from .checker_types import array_parts, is_tuple, subst_type, tuple_elems, type_head
from .diagnostics import CompileError
from .types import is_ref


class DropGlue:
    """Build just the destructor functions reachable from this compilation."""

    def __init__(self, program, hir=None):
        self.types = {it.name: it for it in program.items
                      if isinstance(it, (A.StructDecl, A.EnumDecl))}
        self.destructors = {it.target for it in program.items
                            if isinstance(it, A.ImplBlock) and it.trait_name == "Drop"}
        self.custom_iters = {it.target for it in program.items
                             if isinstance(it, A.ImplBlock) and it.trait_name == "Iterator"}
        # Iter<T> erases the adapter chain. Even an Iter<i32> can own an
        # IntoIter<Trace> underneath a map. Omit cursor cleanup only when
        # the entire translation unit is free of destructors and files.
        self.track_iters = bool(self.destructors) or hir is None or any(
            "File" in ty for ty in hir.node_types.values())
        self._cache = {}
        self._functions = {}

    def iterator(self, ty):
        head, args = type_head(ty)
        return bool(args and head not in self.types and head in (
            "Iter", "Peekable", "Fuse", "Once", "iter::Once", "std::iter::Once",
            "IntoIter", "vec::IntoIter", "std::vec::IntoIter"))

    def callback(self, ty):
        return self.function(ty) if ty and self.needs_drop(ty) else "None"

    def _layout(self, ty):
        if is_tuple(ty):
            return "tuple", [(None, tuple_elems(ty))]
        array = array_parts(ty)
        if array is not None:
            return "sequence", [(None, [array[0]])]
        head, args = type_head(ty)
        if head in ("Vec", "VecDeque", "HashSet") and args:
            return "sequence", [(None, args[:1])]
        if head in ("HashMap", "BTreeMap") and args:
            return "mapping", [(None, args[:2])]
        # BufReader delegates to its wrapped handle. Borrowed readers
        # never close their source.
        if head in ("Box", "BufReader") and args:
            return "box", [(None, args[:1])]
        if head in ("Option", "Result") and args:
            variants = ["_RpSome"] if head == "Option" else ["_RpOk", "_RpErr"]
            return "option", [(cls, [arg]) for cls, arg in zip(variants, args)]
        item = self.types.get(head)
        if item is None:
            return "plain", []
        subst = {p.name: arg for p, arg in zip(item.tparams or [], args or [])}
        if isinstance(item, A.StructDecl):
            return "struct", [(None, [subst_type(t, subst) for _, t in item.fields])]
        return "enum", [(variant, [subst_type(t, subst) for t in fields or []])
                        for variant, fields in item.variants]

    def _owns_file(self, head):
        return head in ("File", "std::fs::File") and head not in self.types

    def needs_drop(self, ty, span=None):
        """Find reachable destructors without recursively growing Python calls.

        Back-propagate from owned leaves only once all edges have been seen.
        This handles cycles with a destructor reachable via a later sibling.
        A recursive instantiation such as List<Vec<T>> inside List<T> may
        never revisit a concrete type, even when no user Drop impl exists.
        """
        if not ty or is_ref(ty):
            return False
        if ty in self._cache:
            return self._cache[ty]
        graph = {}
        live = set()
        stack = [(ty, 0)]
        while stack:
            current, depth = stack.pop()
            if current in graph or is_ref(current):
                continue
            if depth > 128 or len(current) > 32_768 or len(graph) > 16_384:
                raise CompileError(f"overflow while adding drop-check rules for `{ty}`",
                                   code="E0320", span=span,
                                   note="check for recursive fields with growing type arguments")
            graph[current] = []
            if current in self._cache:
                if self._cache[current]:
                    live.add(current)
                continue
            head = type_head(current)[0]
            if (head in self.destructors or self._owns_file(head)
                    or (self.track_iters and self.iterator(current))):
                live.add(current)
            for _, fields in self._layout(current)[1]:
                for child in fields:
                    if not is_ref(child):
                        stack.append((child, depth + 1))
                        graph[current].append(child)
        reverse = {}
        for parent, children in graph.items():
            for child in children:
                reverse.setdefault(child, []).append(parent)
        pending = list(live)
        while pending:
            for parent in reverse.get(pending.pop(), ()):
                if parent not in live:
                    live.add(parent)
                    pending.append(parent)
        self._cache.update((t, t in live) for t in graph)
        return self._cache[ty]

    def function(self, ty):
        if self.iterator(ty):
            return "_rp_drop_iter"
        if ty not in self._functions:
            self._functions[ty] = f"_rp_drop_{len(self._functions)}"
        return self._functions[ty]

    def call(self, ty, value):
        return f"{self.function(ty)}({value})"

    def emit(self, gen):
        # New field types are discovered as parent functions are generated.
        done = set()
        while len(done) < len(self._functions):
            for ty, fn in list(self._functions.items()):
                if ty in done:
                    continue
                done.add(ty)
                gen.emit(f"def {fn}(value):")
                gen.ind += 1
                gen.emit("if value is None:")
                gen.emit("    return")
                head = type_head(ty)[0]
                if self._owns_file(head):
                    gen.emit("value.close()")
                if head in self.destructors:
                    gen.emit("type(value)._rp_drop_impl(value)")
                layout, groups = self._layout(ty)
                for variant, fields in groups:
                    live = [(i, t) for i, t in enumerate(fields) if self.needs_drop(t)]
                    if not live:
                        continue
                    if layout == "box":
                        gen.emit(self.call(fields[0], "value"))
                    elif layout == "sequence":
                        gen.emit("for element in value:")
                        gen.emit("    " + self.call(fields[0], "element"))
                    elif layout == "mapping":
                        gen.emit("for pair in value.items():")
                        for i, field_ty in live:
                            gen.emit("    " + self.call(field_ty, f"pair[{i}]"))
                    else:
                        if variant:
                            cls = variant if layout == "option" else gen.variant_cls[(head, variant)]
                            gen.emit(f"if isinstance(value, {cls}):")
                            gen.ind += 1
                        for i, field_ty in live:
                            if layout == "option":
                                access = "value.value"
                            elif layout == "tuple":
                                access = f"value[{i}]"
                            elif layout == "struct":
                                access = "value." + gen.field_name(self.types[head].fields[i][0])
                            else:
                                access = f"value.f{i}"
                            gen.emit(self.call(field_ty, access))
                        if variant:
                            gen.ind -= 1
                gen.ind -= 1
                gen.emit("")
