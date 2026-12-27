"""Multi-file `mod` loading and flattening for Cargo-style crates.

Rust modules are namespaces; the checker and codegen here use flat symbol
tables.  This pass loads `mod name;` files relative to the declaring file,
then flattens every module item into a unique flat name (`_rpmod_a__b__name`)
and rewrites references, types and `use` imports to match.  Good enough for
real multi-file programs without pretending to be rustc's name resolution.
"""
import copy
from pathlib import Path

from . import ast_nodes as A
from .diagnostics import CompileError, Label
from .lexer import lex
from .macro_expand import MacroExpander
from .parser import Parser
from .types import visible_from
from .mini_std import CORE_MACROS, EXPORTS, MACROS, MINI_STD, STD_MACROS, import_name, library_path, type_name
from .comparison import ComparisonLibrary, ORDERING_METHODS

DEF_ITEMS = (A.FnDecl, A.TypeAlias, A.StructDecl, A.EnumDecl, A.TraitDecl, A.ConstDecl, A.StaticDecl)
BUILTIN_TYPES = {
    "i64", "i8", "i16", "i32", "isize", "u8", "u16", "u32", "usize",
    "f64", "f32", "bool", "char", "str", "String", "Vec", "Option", "Result",
    "Path", "PathBuf", "OsStr", "OsString", "ArgsOs", "Chars", "Iter", "IntoIter", "Once", "Peekable", "Fuse", "IntoIterator",
    "Self", "fn", "Box", "HashMap", "BTreeMap", "HashSet", "VecDeque", "Error",
}

# The value checker accepts canonical owner names after type lowering. At
# source level these paths still require a visible binding or qualification.
NON_PRELUDE_OWNERS = {
    path[-1]: "::".join(path) for path in MINI_STD
    if len(path) == 3 and path[1] in ("collections", "path", "ffi", "fs", "io")
    and path[-1][0].isupper() and path[-1] not in ("Result", "Error")
}

# ----------------------------------------------------------------- loading

def parse_source(source: str, filename: str, *, config=None, source_index=0,
                 read_asset=None, macros=None):
    """Feed expanded tokens directly to the parser, retaining source spans."""
    tokens = lex(source, filename)
    try:
        if macros is None:
            macros = MacroExpander(config=config)
        if ("macro_rules" in source or "macro_use" in source or macros.macros
                or macros.exports or any(macros.imports.values())
                or (macros.module_loader and "mod" in source and "!" in source)):
            tokens = macros.expand_tokens(tokens)
        parser = Parser(tokens, config=config, source_index=source_index, read_asset=read_asset)
        program = parser.parse_program()
        program.macro_exports = macros.exports
        return program
    except RecursionError:
        raise CompileError("source nesting exceeds the parser recursion limit",
                           span=A.Span(1, 1, 1, 1, filename)) from None


def asset_reader(source_path: Path, cache=None):
    """Resolve includes relative to the physical .rs file, even in inline modules."""
    if cache is None:
        cache = {}

    def read_asset(name, span):
        path = source_path.parent / name
        try:
            if path not in cache:
                cache[path] = path.read_bytes()
            return cache[path]
        except (OSError, ValueError) as exc:
            raise CompileError(f"couldn't read `{path}`: {exc}", span=span) from exc

    return read_asset


def load_program(entry: Path, display: str = None, *, config=None, source_offset=0, macro_imports=None):
    """Load `entry` plus every external `mod foo;` it declares.

    Returns (Program, {file_display: source}, root_display).
    """
    entry = Path(entry)
    sources = {}
    assets = {}
    active = []
    macros = MacroExpander(config=config, imports=macro_imports)

    def load_file(path: Path, disp: str, mdir: Path):
        resolved = path.resolve()
        if resolved in active:
            raise CompileError(
                f"circular module file loaded again: `{disp}`",
                span=A.Span(1, 1, 1, 1, disp))
        active.append(resolved)
        try:
            source = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError as exc:
            raise CompileError(f"couldn't read `{disp}`: invalid UTF-8 at byte {exc.start}") from exc
        except OSError as exc:
            raise CompileError(f"couldn't read `{disp}`: {exc.strerror} (os error {exc.errno})",
                               span=A.Span(1, 1, 1, 1, disp))
        # Expansion can require a child module before the rest of the file
        # parses (e.g. #[macro_use]). Reuse that exact AST at its declaration.
        loaded = {}

        def expand_child(name, span, explicit, dirs):
            directory, base = mdir, path.parent
            for part, override in dirs:
                directory = directory / part if override is None else base / override
                base = directory
            item = A.ModDecl(name, None, span=span, source_path=explicit)
            loaded[(span.line, span.col, name)] = external(item, directory, base)

        loader, dirs = macros.module_loader, macros.module_dirs
        macros.module_loader, macros.module_dirs = expand_child, ()
        try:
            sources[disp] = source
            program = parse_source(source, disp, config=config, source_index=source_offset + len(sources),
                                   read_asset=asset_reader(path, assets), macros=macros)
            load_items(program.items, mdir, path.parent, loaded)
        except CompileError as err:
            _fill_file(err, disp)
            raise
        finally:
            macros.module_loader, macros.module_dirs = loader, dirs
        active.pop()
        return program

    def external(item, mdir, path_base):
        if item.source_path is not None:
            selected = path_base / item.source_path
            return load_file(selected, str(selected), selected.parent).items
        cands = [mdir / f"{item.name}.rs", mdir / item.name / "mod.rs"]
        found = [c for c in cands if c.is_file()]
        if not found:
            raise CompileError(
                f"file not found for module `{item.name}`", code="E0583",
                span=item.span,
                labels=[Label(item.span, f"module `{item.name}` is declared here", True)],
                note=f"looked for `{cands[0]}` and `{cands[1]}`")
        if len(found) > 1:
            raise CompileError(
                f"file for module `{item.name}` found at both `{found[0]}` and `{found[1]}`",
                code="E0761", span=item.span,
                help="delete or rename one of the two module files")
        return load_file(found[0], str(found[0]), mdir / item.name).items

    def load_items(items, mdir, path_base, loaded):
        for item in items:
            if not isinstance(item, A.ModDecl):
                continue
            if item.items is None:
                key = item.span.line, item.span.col, item.name
                if key in loaded:
                    item.items = loaded.pop(key)
                else:
                    with macros.module_scope(item.name, item.source_path, False):
                        item.items = external(item, mdir, path_base)
            else:
                directory = mdir / item.name if item.source_path is None else path_base / item.source_path
                load_items(item.items, directory, directory, loaded)

    root_display = display or str(entry)
    try:
        program = load_file(entry, root_display, entry.parent)
    except RecursionError:
        error = CompileError("module nesting exceeds the recursion limit",
                             span=A.Span(1, 1, 1, 1, root_display))
        error.sources = sources
        raise error from None
    except CompileError as err:
        err.sources = sources
        raise
    program.assets = tuple(map(str, assets))
    return program, sources, root_display


def _fill_file(err, filename):
    spans = []
    if getattr(err, "span", None) is not None:
        spans.append(err.span)
    for lab in getattr(err, "labels", []) or []:
        if getattr(lab, "span", None) is not None:
            spans.append(lab.span)
    for sp in spans:
        if not sp.file:
            sp.file = filename


# --------------------------------------------------------------- flattening

class _Module:
    def __init__(self, path, parent=None):
        self.path = path
        self.parent = parent
        self.children = {}
        self.module_aliases = {}
        self.cmp_modules = set()
        self.variant_paths = {}
        self.std_names = {}
        self.no_std = False
        self.libraries = {}
        self.macros = set()
        self.items = []          # non-module, non-module-use items
        self.uses = []           # original UseDecls
        self.keep_uses = []      # mini-std uses left for the checker
        self.declared = {}       # local name -> flat mangled name
        self.visible = {}        # local lookup name -> flat target
        self.item_vis = {}       # local item name -> visibility string
        self.item_kind = {}      # local item name -> rustc-style kind


class _BlockScope(_Module):
    """A lexical item scope shares its module's visibility boundary.

    Qualified paths beginning with self/super/crate must still consult the
    module tree. Only an unqualified lookup consults these inherited maps.
    """

    def __init__(self, parent):
        super().__init__(parent.path, parent)
        self.module_aliases = parent.module_aliases.copy()
        self.cmp_modules = parent.cmp_modules.copy()
        self.variant_paths = parent.variant_paths.copy()
        self.std_names = parent.std_names.copy()
        self.no_std = parent.no_std
        self.libraries = parent.libraries.copy()
        self.macros = parent.macros.copy()
        self.visible = parent.visible.copy()
        self.bindings = set()

    def shadow(self, name):
        self.bindings.add(name)
        self.module_aliases.pop(name, None)
        self.cmp_modules.discard(name)
        self.variant_paths.pop(name, None)
        self.std_names.pop(name, None)
        self.visible.pop(name, None)


class _Flattener:
    def __init__(self, program: A.Program):
        self.program = program
        self.mods = {}
        self.scope = None
        self.block_id = 0
        self.import_scopes = ()
        self.program.block_imports = {}
        self.block_items = []
        self.lengths = {}
        self.allows = []
        self.tparams = ()
        self.item_span = None
        self.declared = {}
        self.mod_vis = {}        # (parent_path, child_name) -> visibility
        self.reexports = {}      # (module_path, bind_name) -> flat target
        self.locals = []
        self.cur = ()
        self.external = getattr(program, "external_crates", ())
        self.extern_prelude = getattr(program, "extern_prelude", {})
        self.alloc_roots = set()

    def _root(self, path):
        # Each linked library has its own meaning of `crate` and pub(crate).
        return path[:1] if path and path[0] in self.external else ()

    def _scope_visibility(self, path, item):
        root = self._root(path)
        if not root:
            return
        def narrow(vis):
            if vis == "crate":
                return "in:" + root[0]
            if vis.startswith("in:crate::"):
                return "in:" + root[0] + vis[len("in:crate"):]
            return vis

        if hasattr(item, "visibility"):
            item.visibility = narrow(item.visibility)
        if isinstance(item, A.StructDecl):
            item.field_vis = {name: narrow(vis) for name, vis in item.field_vis.items()}
        if isinstance(item, A.ImplBlock):
            for method in item.methods:
                method.visibility = narrow(method.visibility)

    # ---------------------------------------------------------- build tree
    def build(self, items, path, parent, no_std=False):
        m = _Module(path, parent)
        self.mods[path] = m
        if path == self._root(path):
            # Linked targets have independent extern and language preludes.
            m.no_std = no_std
            m.libraries = {"core": "core"}
            if not no_std:
                m.libraries["std"] = "std"
            m.macros = set(CORE_MACROS if no_std else STD_MACROS)
        else:
            m.no_std = parent.no_std
            m.libraries = parent.libraries.copy()
            m.macros = parent.macros.copy()
        # Root extern declarations populate the extern prelude before any
        # children are traversed, even when written below a mod declaration.
        for it in items:
            if isinstance(it, A.ExternCrate):
                self._declare_extern(m, it)
        for it in items:
            self._scope_visibility(path, it)
            if isinstance(it, A.ModDecl):
                self.mod_vis[(path, it.name)] = getattr(it, "visibility", "private")
                child = self.build(it.items or [], path + (it.name,), m, getattr(it, "no_std", False))
                if path or it.name not in self.external or not self.extern_prelude:
                    m.children[it.name] = child
            elif isinstance(it, A.UseDecl):
                m.uses.append(it)
            elif isinstance(it, A.ExternCrate) and it.name in self.extern_prelude.get(self._root(path), {}):
                continue
            else:
                m.items.append(it)
                if isinstance(it, DEF_ITEMS):
                    m.declared[it.name] = None
                    m.item_vis[it.name] = getattr(it, "visibility", "private")
                    kind = "item"
                    if isinstance(it, A.FnDecl):
                        kind = "function"
                    elif isinstance(it, A.TypeAlias):
                        kind = "type alias"
                    elif isinstance(it, A.StructDecl):
                        kind = "struct"
                    elif isinstance(it, A.EnumDecl):
                        kind = "enum"
                    elif isinstance(it, A.TraitDecl):
                        kind = "trait"
                    elif isinstance(it, A.ConstDecl):
                        kind = "constant"
                    elif isinstance(it, A.StaticDecl):
                        kind = "static"
                    m.item_kind[it.name] = kind
        for alias, target in self.extern_prelude.get(self._root(path), {}).items():
            if alias not in m.children and alias not in m.declared:
                m.module_aliases[alias] = target
        for alias, binding in m.std_names.items():
            if alias in m.children or alias in m.declared or alias in m.module_aliases:
                raise CompileError(f"the name `{alias}` is defined multiple times",
                                   code="E0260", span=binding.span)
        return m

    def _declare_extern(self, module, item):
        name = item.alias or item.name
        root = self._root(module.path)
        if item.name in EXPORTS:
            if item.name in ("alloc", "std"):
                # Linking the library exposes its inherent impls (e.g.
                # [T]::to_vec), even with an anonymous extern declaration.
                self.alloc_roots.add(root)
            if getattr(item, "macro_use", False):
                if module.path != root:
                    raise CompileError("an extern crate loading macros must be at the crate root",
                                       code="E0468", span=item.span)
                module.macros.update(MACROS[item.name])
            if name == "_":
                return
            if name in module.std_names:
                raise CompileError(f"the name `{name}` is defined multiple times",
                                   code="E0259", span=item.span)
            if root == module.path:
                module.libraries[name] = item.name
            binding = A.UseDecl([item.name], item.span, name, visibility=getattr(item, "visibility", "private"))
            binding.library = (item.name,)
            module.std_names[name] = binding
        elif item.name in self.extern_prelude.get(root, {}):
            if name != "_":
                module.module_aliases[name] = self.extern_prelude[root][item.name]

    def _library(self, module, parts, span, *, importing=False):
        """Resolve source paths before lowering to shared standard item names."""
        first, *tail = parts
        absolute = first.startswith("::")
        name = first[2:] if absolute else first
        if not absolute:
            declaration = module.std_names.get(name)
            if declaration and hasattr(declaration, "library"):
                declaration.type_used = True
                return declaration.library + tuple(tail)
            if name in module.visible or name in self.mods[module.path].children:
                return None
        if name in module.module_aliases:
            return None
        if name in module.libraries:
            return (module.libraries[name], *tail)
        if (name in EXPORTS and (tail or importing)) or absolute:
            raise CompileError(f"cannot find crate `{name}` in this scope",
                               code="E0432" if importing else "E0433", span=span)
        return None

    def _source_path(self, parts, span):
        source = self._library(self.scope, parts, span)
        if source:
            return library_path(source, span)
        if parts[0].startswith("::"):
            return [parts[0][2:], *parts[1:]]
        return parts

    def _library_use(self, module, item):
        path = item.path
        if getattr(item, "absolute", False) and not path[0].startswith("::"):
            path = ["::" + path[0], *path[1:]]
        source = self._library(module, path, item.span, importing=True)
        if not source:
            if path[0].startswith("::"):
                path[0] = path[0][2:]
            return False
        if len(source) > 1 and source[-1] == "self":
            # A grouped self import names the module only. For example
            # alloc::vec::{self, Vec} does not bring vec! into scope.
            item.type_namespace_only = True
            source = source[:-1]
        if source[-1] != "*" and source[-1] != import_name(item):
            item.alias = import_name(item).removeprefix("::")
        item.library = source
        item.path = library_path(source, item.span, importing=True)
        if not self.comparison.bind(module, item):
            self._save_std_use(module, item)
        return True

    def assign_names(self):
        used = set(self.mods[()].declared)
        for path, m in self.mods.items():
            for name in list(m.declared):
                flat = name
                if path:
                    flat = "_rpmod_" + "_".join(path) + "__" + name
                    while flat in used:
                        flat += "_"
                    used.add(flat)
                m.declared[name] = self.declared[(path, name)] = flat

    # -------------------------------------------------------------- lookup
    def _module_ref(self, cur, parts):
        p = list(parts)
        if not p:
            return None
        if p[0] in self.scope.module_aliases:
            base = self.scope.module_aliases[p.pop(0)]
        elif p[0] == "crate":
            base = self._root(cur)
            p = p[1:]
        elif p[0] == "self":
            base = cur
            p = p[1:]
        elif p[0] == "super":
            base = cur
            while p and p[0] == "super":
                if base == self._root(cur):
                    raise CompileError("there are too many leading `super` keywords", code="E0433")
                base = base[:-1]
                p = p[1:]
        else:
            if p[0] in self.mods[cur].children:
                base = cur
            elif p[0] in self.mods[self._root(cur)].children:
                base = self._root(cur)
            else:
                return None
        m = base
        for seg in p:
            if seg in self.mods[m].children:
                self._check_mod_visible(m, seg, cur, None)
                m = m + (seg,)
            else:
                return None
        return m

    def _check_mod_visible(self, parent, seg, cur, span):
        vis = self.mod_vis.get((parent, seg), "private")
        if not visible_from(parent, vis, cur):
            raise CompileError(
                f"module `{seg}` is private", code="E0603", span=span,
                labels=[Label(span, f"private module", True)],
                note=f"the module `{seg}` is defined here and is not visible from this module")

    def resolve_parts(self, cur, parts, span=None, *, importing=None):
        """Rewrite an item path like `crate::math::add` -> flat name list."""
        p = list(parts)
        if not p:
            return None
        comparison = self.comparison.resolve(self.scope, p)
        if comparison:
            return comparison
        vis = self.scope.visible
        if p[0] in self.scope.module_aliases:
            base = self.scope.module_aliases[p.pop(0)]
        elif p[0] in ("crate", "self", "super"):
            base = self._root(cur)
            if p[0] == "self":
                base = cur
                p = p[1:]
            elif p[0] == "super":
                base = cur
                while p and p[0] == "super":
                    if base == self._root(cur):
                        raise CompileError("there are too many leading `super` keywords", code="E0433", span=span)
                    base = base[:-1]
                    p = p[1:]
            else:
                p = p[1:]
        elif p[0] in self.mods[cur].children:
            base = cur
        elif p[0] in self.mods[self._root(cur)].children:
            base = self._root(cur)
        else:
            tgt = vis.get(p[0])
            if tgt is not None:
                return [tgt] + p[1:]
            return None
        m = base
        while p and p[0] in self.mods[m].children:
            self._check_mod_visible(m, p[0], cur, span)
            m = m + (p[0],)
            p = p[1:]
        if not p:
            return None
        tgt = self.declared.get((m, p[0]))
        if tgt is not None:
            iv = self.mods[m].item_vis.get(p[0], "private")
            if not visible_from(m, iv, cur):
                kind = self.mods[m].item_kind.get(p[0], "item")
                raise CompileError(
                    f"{kind} `{p[0]}` is private", code="E0603", span=span,
                    labels=[Label(span, f"private {kind}", True)] if span is not None else None,
                    note=f"the {kind} `{p[0]}` is defined here and is not visible from this module")
            return [tgt] + p[1:]
        imported = self.mods[m].std_names.get(p[0])
        if imported:
            if not visible_from(m, imported.visibility, cur):
                raise CompileError(f"import `{p[0]}` is private", code="E0603", span=span)
            imported.type_used = True
            if hasattr(imported, "library"):
                path = imported.library + tuple(p[1:])
                if importing is not None:
                    importing.library = path
                return library_path(path, span, importing=importing is not None)
            return list(imported.path) + p[1:]
        re_tgt = self.reexports.get((m, p[0]))
        if re_tgt is not None:
            name, visibility = re_tgt
            if not visible_from(m, visibility, cur):
                raise CompileError(f"import `{p[0]}` is private", code="E0603", span=span)
            return [name] + p[1:]
        return None

    def _is_std_path(self, parts):
        return parts and parts[0] in ("std", "core", "alloc")

    def _save_std_use(self, module, item):
        if item.path[-1] == "self" and len(item.path) > 1:
            item.path = item.path[:-1]
        source = getattr(item, "library", tuple(item.path))
        if item.path[-1] != "*":
            local = import_name(item)
            if (local in module.std_names and not local.startswith("_:")
                    and not getattr(module.std_names[local], "from_glob", False)):
                raise CompileError(f"the name `{local}` is defined multiple times",
                                   code="E0252", span=item.span)
            if local in module.declared:
                raise CompileError(f"the name `{local}` is defined multiple times",
                                   code="E0255", span=item.span)
            module.std_names[local] = item
            if (len(source) == 4 and source[1:3] in (("option", "Option"), ("result", "Result"))):
                module.variant_paths[local] = list(source[2:])
            if len(source) == 1:
                return
        elif tuple(item.path[:-1]) in MINI_STD or len(source) == 2:
            # Glob members participate in type and path resolution as well
            # as call checking. Explicit declarations always take precedence.
            for suffix in sorted(EXPORTS[source[0]]):
                if suffix[:-1] != source[1:-1]:
                    continue
                target = ("std", *suffix)
                member = A.UseDecl(list(target), span=item.span)
                member.library = (source[0], *suffix)
                member.visibility = item.visibility
                member.from_glob = True
                if isinstance(module, _BlockScope):
                    if target[-1] in module.bindings:
                        continue
                    module.shadow(target[-1])
                if target[-1] not in module.declared:
                    module.std_names.setdefault(target[-1], member)
            if source[0] == "alloc" or len(source) == 2:
                # The checker's canonical std glob would expose std-only items.
                return
        module.keep_uses.append(item)

    def _bind_variant(self, module, use, parts):
        if len(parts) != 2 or parts[0] not in self.enum_variants:
            return False
        variants = self.enum_variants[parts[0]]
        if parts[1] == "*":
            for v in variants:
                if isinstance(module, _BlockScope):
                    if v in module.bindings:
                        continue
                    module.shadow(v)
                module.variant_paths.setdefault(v, [parts[0], v])
            module.keep_uses.append(A.UseDecl(parts, span=use.span, allows=use.allows))
        elif parts[1] in variants:
            module.variant_paths[use.alias or parts[1]] = parts
        else:
            return False
        return True

    def process_uses(self):
        # visible = own declared items, plus root items as a lenient fallback
        for path, m in self.mods.items():
            m.visible = dict(m.declared)
            root = self._root(path)
            if path != root:
                for nm, tgt in self.mods[root].declared.items():
                    m.visible.setdefault(nm, tgt)
        self.enum_variants = {}
        for module in self.mods.values():
            for item in module.items:
                if isinstance(item, A.EnumDecl):
                    self.enum_variants[module.declared[item.name]] = [v for v, _ in item.variants]
            # Make direct imports available to child modules independent of order.
            for use in module.uses:
                self._library_use(module, use)
        # Resolve package library re-exports before importing them into a
        # binary or integration target, regardless of file declaration order.
        order = sorted(self.mods.items(), key=lambda pair: not self._root(pair[0]))
        for path, m in order:
            self.scope = m
            self._bind_imports(m)

    def _bind_imports(self, m):
        # A use can refer to another import later in the same scope.
        # Retry deferred paths only while more prefixes become visible.
        pending = [u for u in m.uses if not hasattr(u, "library")]
        while pending:
            skipped = [u for u in pending if not self._bind_import(m, u)]
            if len(skipped) == len(pending):
                m.keep_uses.extend(skipped)  # checker diagnoses unresolved paths
                break
            pending = skipped

    def _bind_import(self, m, u):
        path = m.path
        if self._library_use(m, u):
            return True
        if self.comparison.bind(m, u):
            return True
        parts = list(u.path)
        if len(parts) > 1 and parts[-1] == "self":
            parts.pop()
        source = m.std_names.get(parts[0])
        if source and source is not u:
            source.type_used = True
            u.path = list(source.path) + parts[1:]
            if not self.comparison.bind(m, u):
                self._save_std_use(m, u)
            return True
        if parts and parts[-1] == "*":
            target = self._module_ref(path, parts[:-1])
            if target is None:
                # Local enum glob (`use List::*;` or `use mod_a::List::*;`):
                # rewrite the enum prefix to its flattened name for the checker.
                enum_res = self.resolve_parts(path, parts[:-1], u.span, importing=u)
                if hasattr(u, "library"):
                    u.library += ("*",)
                    u.path = [*enum_res, "*"]
                    if not self.comparison.bind(m, u):
                        self._save_std_use(m, u)
                    return True
                return (enum_res is not None and len(enum_res) == 1
                        and self._bind_variant(m, u, [enum_res[0], "*"]))
            # Module globs also import names brought into scope by
            # visible library imports, e.g. a no_std child's use super::*.
            for name, item in list(self.mods[target].std_names.items()):
                if (name.startswith("_:") or name in m.visible or name in m.declared
                        or not visible_from(target, item.visibility, path)):
                    continue
                if isinstance(m, _BlockScope) and name in m.bindings:
                    continue
                member = copy.copy(item)
                member.visibility = u.visibility if item.visibility == "pub" else "private"
                member.from_glob = True
                m.std_names.setdefault(name, member)
            exported = {name: (flat, self.mods[target].item_vis[name])
                        for name, flat in self.mods[target].declared.items()}
            exported.update({name: info for (module, name), info in self.reexports.items()
                             if module == target})
            for name, (tgt, iv) in exported.items():
                if visible_from(target, iv, path):
                    if isinstance(m, _BlockScope) and name not in m.bindings:
                        m.shadow(name)
                    m.visible.setdefault(name, tgt)
                    if u.visibility != "private" and iv == "pub":
                        self.reexports[(path, name)] = (tgt, u.visibility)
            return True
        module = self._module_ref(path, parts)
        if module is not None:
            m.module_aliases[u.alias or parts[-1]] = module
            return True
        res = self.resolve_parts(path, parts, u.span, importing=u)
        if res and self._bind_variant(m, u, res):
            return True
        if res and self._is_std_path(res):
            u.alias = u.alias or parts[-1]
            u.path = res
            if not self.comparison.bind(m, u):
                self._save_std_use(m, u)
            return True
        if res is None or len(res) != 1:
            return False
        bind = u.alias or parts[-1]
        if getattr(u, "visibility", "private") != "private":
            # re-exporting a private item is rejected (E0364)
            last_m = path
            rest = list(parts)
            if rest and rest[0] in ("crate", "self", "super") or (
                    rest and rest[0] in self.mods[path].children):
                if rest and rest[0] == "self":
                    last_m, rest = path, rest[1:]
                elif rest and rest[0] == "super":
                    last_m = path
                    while rest and rest[0] == "super":
                        last_m = last_m[:-1]
                        rest = rest[1:]
                elif rest and rest[0] == "crate":
                    last_m, rest = self._root(path), rest[1:]
            while rest and rest[0] in self.mods.get(last_m, _Module(())).children:
                last_m = last_m + (rest[0],)
                rest = rest[1:]
            if rest and (last_m, rest[0]) in self.declared:
                iv = self.mods[last_m].item_vis.get(rest[0], "private")
                kind_dir = self.mods[last_m].item_kind.get(rest[0], "item")
                if iv in ("private", "self") or (u.visibility == "pub" and iv != "pub"):
                    raise CompileError(
                        f"`{rest[0]}` is private, and cannot be re-exported",
                        code="E0364", span=u.span,
                        labels=[Label(u.span, "private item cannot be re-exported", True)],
                        note=f"consider marking `{rest[0]}` as `pub` in the imported module")
            self.reexports[(path, bind)] = (res[0], u.visibility)
        m.visible[bind] = res[0]
        return True

    # ---------------------------------------------------------- type strings
    def rewrite_type(self, t, tparams=None, *, span=None):
        if not t:
            return t
        if tparams is None:
            tparams = self.tparams
        out = []
        i = 0
        n = len(t)
        while i < n:
            c = t[i]
            if c == "'" and i + 1 < n and (t[i + 1].isalpha() or t[i + 1] == "_"):
                j = i + 1
                while j < n and (t[j].isalnum() or t[j] == "_"):
                    j += 1
                out.append(t[i:j])
                i = j
                continue
            if t.startswith("::", i) and i and t[i - 1] == ">" and t[i - 2:i] != "->":
                # An associated item following a generic or qualified type
                # is not an absolute path or a new lookup in this scope.
                j = i + 2
                while j < n and (t[j].isalnum() or t[j] == "_"):
                    j += 1
                out.append(t[i:j])
                i = j
                continue
            if c.isalpha() or c == "_" or t.startswith("::", i):
                j = i + 2 if c == ":" else i
                while j < n and (t[j].isalnum() or t[j] == "_"):
                    j += 1
                segs = [t[i:j]]
                k = j
                end = j
                while True:
                    p = k
                    while p < n and t[p] == " ":
                        p += 1
                    if t.startswith("::", p):
                        p += 2
                        while p < n and t[p] == " ":
                            p += 1
                        q = p
                        if q < n and (t[q].isalpha() or t[q] == "_"):
                            while q < n and (t[q].isalnum() or t[q] == "_"):
                                q += 1
                            segs.append(t[p:q])
                            k = q
                            end = q
                            continue
                    break
                rewritten = self._rewrite_type_chain(segs, tparams, span)
                if rewritten is not None:
                    out.append(rewritten)
                else:
                    out.append(t[i:end])
                i = end
                continue
            out.append(c)
            i += 1
        return "".join(out)

    def _rewrite_type_chain(self, segs, tparams, span):
        m = self.scope
        if segs[0] in tparams:
            return None
        item = m.std_names.get(segs[0])
        self._check_prelude_type(segs[0], span or self.item_span, len(segs) > 1)
        expanded = self._source_path(segs, span or self.item_span)
        path = tuple(expanded)
        if item and not hasattr(item, "library"):
            path = tuple(item.path) + tuple(segs[1:])
        canonical = type_name(path)
        if canonical and not (path[:2] == ("std", "cmp") and canonical in ("Ordering", "Reverse")):
            # Preserve qualification through type-alias expansion if a local
            # alias uses the same spelling, e.g. type Result<T> = std::result::Result<...>.
            if canonical in m.declared and not item:
                return "::".join(path)
            if item:
                item.type_used = True
            return canonical
        if len(segs) == 1:
            name = segs[0]
            if name in NON_PRELUDE_OWNERS and name not in m.visible:
                raise CompileError(f"cannot find type `{name}` in this scope",
                                   code="E0412", span=span or self.item_span,
                                   help=f"consider importing `{NON_PRELUDE_OWNERS[name]}`")
            return m.visible.get(name)
        res = self.resolve_parts(self.cur, expanded)
        if res is not None:
            return type_name(tuple(res)) or "::".join(res)
        if segs[0] in m.visible:
            return "::".join([m.visible[segs[0]]] + segs[1:])
        return None

    def _check_prelude_type(self, name, span, owner):
        m = self.scope
        if (m.no_std and name in ("Vec", "String", "Box", "ToString", "ToOwned")
                and name not in m.std_names and name not in m.visible and name not in self.tparams):
            raise CompileError(f"cannot find type `{name}` in this scope",
                               code="E0433" if owner else "E0412", span=span,
                               note="the core prelude does not include allocation types")

    def _check_macro(self, expr, prefix):
        if isinstance(expr, A.WriteMacro):
            name = "writeln" if expr.newline else "write"
        else:
            name = getattr(expr, "macro_name", None) or getattr(expr, "name", None)
        if prefix:
            source = self._library(self.scope, prefix, expr.span)
            if source and len(source) == 1 and name in MACROS[source[0]]:
                return
            raise CompileError(f"cannot resolve macro `{'::'.join(prefix)}::{name}!`",
                               code="E0433", span=expr.span)
        if name in self.scope.macros:
            return
        item = self.scope.std_names.get(name)
        if (item and tuple(item.path) == ("std", name)
                and not getattr(item, "type_namespace_only", False)):
            item.type_used = True
            return
        raise CompileError(f"cannot find macro `{name}!` in this scope", span=expr.span)

    # ------------------------------------------------------------- scopes
    def push(self, names=(), *, items=(), boundary=None):
        self.locals.append((set(names), items, boundary))

    def pop(self):
        self.locals.pop()

    def bind(self, names):
        if self.locals:
            self.locals[-1][0].update(n for n in names if n)

    def is_local(self, name, span):
        crossed = None
        for names, items, boundary in reversed(self.locals):
            if name in names:
                if crossed in (A.ConstDecl, A.StaticDecl):
                    raise CompileError("attempt to use a non-constant value in a constant",
                                       code="E0435", span=span)
                if crossed:
                    raise CompileError("can't capture dynamic environment in a fn item",
                                       code="E0434", span=span,
                                       help="pass the binding as an argument or use a closure")
                return True
            if name in items:
                return False
            crossed = crossed or boundary
        return False

    # ------------------------------------------------------------ patterns
    def pat_bindings(self, p):
        out = []
        if isinstance(p, A.PatIdent):
            out.append(p.name)
        elif isinstance(p, A.PatAt):
            out.append(p.name)
            out.extend(self.pat_bindings(p.sub))
        elif isinstance(p, A.PatTuple):
            for x in p.items:
                out.extend(self.pat_bindings(x))
        elif isinstance(p, A.PatOr):
            for x in p.alts:
                out.extend(self.pat_bindings(x))
        elif isinstance(p, A.PatRef):
            out.extend(self.pat_bindings(p.sub))
        elif isinstance(p, A.PatPath):
            for x in (p.sub or []):
                out.extend(self.pat_bindings(x))
        return out

    def rx_pat(self, p):
        if p is None:
            return None
        if isinstance(p, A.PatIdent) and not p.is_ref and not p.is_mut:
            variant = self.scope.variant_paths.get(p.name)
            if variant:
                if p.name in self.scope.std_names:
                    self.scope.std_names[p.name].type_used = True
                return A.PatPath(list(variant), [], span=p.span)
        if isinstance(p, A.PatPath):
            if len(p.parts) == 1 and p.parts[0] in self.scope.variant_paths:
                p.parts = list(self.scope.variant_paths[p.parts[0]])
            p.parts = self._source_path(p.parts, p.span)
            if len(p.parts) >= 4 and p.parts[:2] in (["std", "option"], ["std", "result"]):
                p.parts = p.parts[2:]
            res = self.resolve_parts(self.cur, p.parts)
            if res is not None:
                p.parts = res
            p.sub = [self.rx_pat(x) for x in (p.sub or [])]
        elif isinstance(p, A.PatTuple):
            p.items = [self.rx_pat(x) for x in p.items]
        elif isinstance(p, A.PatOr):
            p.alts = [self.rx_pat(x) for x in p.alts]
        elif isinstance(p, A.PatRef):
            p.sub = self.rx_pat(p.sub)
        elif isinstance(p, A.PatAt):
            p.sub = self.rx_pat(p.sub)
        return p

    # --------------------------------------------------------- expressions
    def rx_expr(self, e):
        if e is None:
            return None
        prefix = getattr(e, "prefix", None)
        if prefix or isinstance(e, (A.Macro, A.WriteMacro)):
            self._check_macro(e, prefix)
        if isinstance(e, (A.Ident, A.Path, A.StructLit)) and e.turbofish:
            e.turbofish = [self.rewrite_type(t) for t in e.turbofish]
        if isinstance(e, A.Path) and e.owner_args:
            e.owner_args = [self.rewrite_type(t) for t in e.owner_args]
        if isinstance(e, A.Ident):
            if not self.is_local(e.name, e.span):
                imported = self.scope.std_names.get(e.name)
                if imported is not None:
                    imported.type_used = True
                    parts = list(imported.path)
                    if len(parts) == 4 and parts[:2] in (["std", "option"], ["std", "result"]):
                        parts = parts[2:]
                    return A.Path(parts, span=e.span, turbofish=e.turbofish)
                variant = self.scope.variant_paths.get(e.name)
                if variant:
                    return A.Path(list(variant), span=e.span)
                tgt = self.scope.visible.get(e.name)
                if tgt is not None:
                    e.name = tgt
                    e.resolved_item = True
            return e
        if isinstance(e, A.Path):
            self._check_prelude_type(e.parts[0], e.span, True)
            imported = self.scope.std_names.get(e.parts[0])
            if imported is not None and not hasattr(imported, "library"):
                imported.type_used = True
                e.parts = list(imported.path) + e.parts[1:]
            else:
                e.parts = self._source_path(e.parts, e.span)
            if len(e.parts) >= 4 and e.parts[:2] in (["std", "option"], ["std", "result"]):
                e.parts = e.parts[2:]
            res = self.resolve_parts(self.cur, e.parts, e.span)
            if res is None and e.parts[0] in NON_PRELUDE_OWNERS and e.parts[0] not in self.tparams:
                raise CompileError(f"cannot find type `{e.parts[0]}` in this scope",
                                   span=e.span, code="E0433",
                                   help=f"consider importing `{NON_PRELUDE_OWNERS[e.parts[0]]}`")
            if res is not None:
                if len(res) == 1:
                    return A.Ident(res[0], span=e.span, turbofish=e.turbofish, resolved_item=True)
                return A.Path(res, span=e.span, turbofish=e.turbofish, owner_args=e.owner_args)
            return e
        if isinstance(e, A.Unary):
            e.expr = self.rx_expr(e.expr)
        elif isinstance(e, A.Cast):
            e.expr = self.rx_expr(e.expr)
            e.ty = self.rewrite_type(e.ty)
        elif isinstance(e, A.Binary):
            e.left = self.rx_expr(e.left)
            e.right = self.rx_expr(e.right)
        elif isinstance(e, A.Call):
            e.callee = self.rx_expr(e.callee)
            e.args = [self.rx_expr(a) for a in e.args]
        elif isinstance(e, A.MethodCall):
            if self.scope.no_std:
                e.no_alloc = self._root(self.cur) not in self.alloc_roots
                if e.name in ("to_string", "to_owned"):
                    trait = ("std", "string", "ToString") if e.name == "to_string" else ("std", "borrow", "ToOwned")
                    # Trait method visibility is lexical even when alloc is
                    # linked. An alias, including 'as _', imports the trait.
                    for item in self.scope.std_names.values():
                        if tuple(item.path) == trait:
                            item.type_used = True
                            break
                    else:
                        e.no_to_string_trait = True
            if e.name in ORDERING_METHODS:
                self.comparison.require("Ordering")
            e.recv = self.rx_expr(e.recv)
            e.args = [self.rx_expr(a) for a in e.args]
            if e.turbofish:
                e.turbofish = [self.rewrite_type(t) for t in e.turbofish]
        elif isinstance(e, A.Field):
            e.recv = self.rx_expr(e.recv)
        elif isinstance(e, A.Index):
            e.recv = self.rx_expr(e.recv)
            e.index = self.rx_expr(e.index)
        elif isinstance(e, (A.Macro, A.WriteMacro)):
            if isinstance(e, A.WriteMacro):
                e.target = self.rx_expr(e.target)
            if e.fmt is not None:
                # The format parser discovers captures after flattening.
                # Preserve this module's item aliases for that late lookup.
                e.format_scope = self.scope.visible
            if isinstance(e, A.Macro) and e.name == "matches":
                e.args = [self.rx_expr(e.args[0]), self.rx_pat(e.args[1])]
            else:
                e.args = [self.rx_expr(a) for a in e.args]
        elif isinstance(e, A.StructLit):
            segs = e.name.lstrip(":").split("::")
            if e.name.startswith("::"):
                segs[0] = "::" + segs[0]
            segs = self._source_path(segs, e.span)
            res = self.resolve_parts(self.cur, segs, e.span)
            if res is not None:
                e.name = "::".join(res)
            else:
                if e.name in self.scope.visible:
                    e.name = self.scope.visible[e.name]
            e.fields = [(fn, self.rx_expr(v)) for fn, v in e.fields]
            e.update = self.rx_expr(e.update)
        elif isinstance(e, A.Range):
            e.start = self.rx_expr(e.start)
            e.end = self.rx_expr(e.end)
        elif isinstance(e, A.IfExpr):
            e.cond = self.rx_expr(e.cond)
            e.then = self.rx_block(e.then)
            if e.els is not None:
                e.els = self.rx_block(e.els)
        elif isinstance(e, A.IfLetExpr):
            e.pattern = self.rx_pat(e.pattern)
            e.value = self.rx_expr(e.value)
            self.push(self.pat_bindings(e.pattern))
            e.then = self.rx_block(e.then)
            self.pop()
            if e.els is not None:
                e.els = self.rx_block(e.els)
        elif isinstance(e, A.Loop):
            e.body = self.rx_block(e.body)
        elif isinstance(e, A.Break):
            e.value = self.rx_expr(e.value)
        elif isinstance(e, A.BlockExpr):
            e.block = self.rx_block(e.block)
        elif isinstance(e, A.MatchExpr):
            e.scrut = self.rx_expr(e.scrut)
            for arm in e.arms:
                self.rx_arm(arm)
            e.arms = [a for a in e.arms if a is not None]
        elif isinstance(e, A.ArrayLit):
            e.items = [self.rx_expr(x) for x in e.items]
        elif isinstance(e, A.TupleLit):
            e.items = [self.rx_expr(x) for x in e.items]
        elif isinstance(e, A.Closure):
            if e.return_type:
                e.return_type = self.rewrite_type(e.return_type)
            for p in e.params:
                if p.ty:
                    p.ty = self.rewrite_type(p.ty)
                if p.pat is not None:
                    p.pat = self.rx_pat(p.pat)
            names = []
            for p in e.params:
                if p.name:
                    names.append(p.name)
                if p.pat is not None:
                    names.extend(self.pat_bindings(p.pat))
            self.push(names)
            e.body = self.rx_expr(e.body)
            self.pop()
        elif isinstance(e, (A.TryExpr, A.Return)):
            e.expr = self.rx_expr(e.expr)
        elif isinstance(e, A.Assign):
            e.place = self.rx_expr(e.place)
            e.value = self.rx_expr(e.value)
        elif isinstance(e, A.Let):
            return self.rx_stmt(e)
        return e

    def rx_arm(self, arm):
        arm.pattern = self.rx_pat(arm.pattern)
        self.push(self.pat_bindings(arm.pattern))
        if arm.guard is not None:
            arm.guard = self.rx_expr(arm.guard)
        if isinstance(arm.body, A.Block):
            arm.body = self.rx_block(arm.body)
        else:
            arm.body = self.rx_expr(arm.body)
        self.pop()

    # ---------------------------------------------------------- statements
    def _enter_block(self, block):
        """Declare all items before resolving any of their signatures or bodies."""
        self.block_id += 1
        key = self.block_id
        scope = self.scope = _BlockScope(self.scope)
        imported = set()
        for item in block.items:
            if isinstance(item, A.UseDecl):
                item.visibility = "private"  # a block cannot publish a module export
                item.allows[:0] = self.allows
                scope.uses.append(item)
                if item.path[-1] == "*" or item.alias == "_":
                    continue
                name = import_name(item)
                if name in imported:
                    raise CompileError(f"the name `{name}` is defined multiple times",
                                       code="E0252", span=item.span)
                imported.add(name)
            elif isinstance(item, DEF_ITEMS):
                name = item.name
                if name in scope.declared:
                    raise CompileError(f"the name `{name}` is defined multiple times",
                                       code="E0428", span=item.span)
                # Items need a stable identity independent of other blocks
                # with identically named declarations, including local main.
                symbol = f"_rpblock_{key}__{name}"
                while symbol in self.comparison.occupied:
                    symbol += "_"
                self.comparison.occupied.add(symbol)
                scope.declared[name] = symbol
                if isinstance(item, A.EnumDecl):
                    self.enum_variants[symbol] = [v for v, _ in item.variants]
            else:
                continue
            if name in imported and name in scope.declared:
                raise CompileError(f"the name `{name}` is defined multiple times",
                                   code="E0255", span=item.span)
            scope.shadow(name)

        scope.visible.update(scope.declared)
        for use in scope.uses:
            self._library_use(scope, use)
        self._bind_imports(scope)
        if scope.keep_uses:
            self.program.block_imports[key] = scope.keep_uses
            self.import_scopes = (key,) + self.import_scopes

        declarations = {}
        for item in block.items:
            if not isinstance(item, A.UseDecl):
                declarations.setdefault(getattr(item, "statement_index", 0), []).append(item)
        block.items = []
        return declarations

    def rx_block(self, b):
        if b is None:
            return None
        saved = self.scope, self.import_scopes
        declarations = self._enter_block(b) if b.items else None
        if self.import_scopes:
            b.import_scopes = self.import_scopes
        # Array lengths belong to the containing item for const evaluation,
        # but names in a local annotation are resolved in this block.
        if hasattr(b, "array_lengths"):
            self.lengths.update((key, self.rx_expr(expr)) for key, expr in b.array_lengths.items())
            del b.array_lengths
        if declarations is None:
            self.push()
            b.stmts = [self.rx_stmt(s) for s in b.stmts]
        else:
            self.push(items=self.scope.bindings)
            for index in range(len(b.stmts) + 1):
                for item in declarations.get(index, ()):
                    self._scope_visibility(self.cur, item)
                    self.push(boundary=type(item))
                    self.block_items.append(self.rx_item(item))
                    self.pop()
                if index < len(b.stmts):
                    b.stmts[index] = self.rx_stmt(b.stmts[index])
        if b.tail is not None:
            b.tail = self.rx_expr(b.tail)
        self.pop()
        self.scope, self.import_scopes = saved
        return b

    def rx_stmt(self, s):
        if isinstance(s, A.Let):
            if s.ty:
                s.ty = self.rewrite_type(s.ty, span=s.span)
            s.value = self.rx_expr(s.value)
            if s.else_block is not None:
                s.else_block = self.rx_block(s.else_block)
            if s.pat is not None:
                s.pat = self.rx_pat(s.pat)
                self.bind(self.pat_bindings(s.pat))
            elif s.name:
                self.bind([s.name])
            return s
        if isinstance(s, A.ExprStmt):
            s.expr = self.rx_expr(s.expr)
        elif isinstance(s, A.Return):
            s.expr = self.rx_expr(s.expr)
        elif isinstance(s, A.Break):
            s.value = self.rx_expr(s.value)
        elif isinstance(s, A.While):
            s.cond = self.rx_expr(s.cond)
            s.body = self.rx_block(s.body)
        elif isinstance(s, A.WhileLet):
            s.pattern = self.rx_pat(s.pattern)
            s.value = self.rx_expr(s.value)
            self.push(self.pat_bindings(s.pattern))
            s.body = self.rx_block(s.body)
            self.pop()
        elif isinstance(s, A.Loop):
            s.body = self.rx_block(s.body)
        elif isinstance(s, A.For):
            s.iter = self.rx_expr(s.iter)
            if s.pat is not None:
                s.pat = self.rx_pat(s.pat)
            names = []
            if s.var:
                names.append(s.var)
            if s.pat is not None:
                names.extend(self.pat_bindings(s.pat))
            self.push(names)
            s.body = self.rx_block(s.body)
            self.pop()
        elif isinstance(s, A.UnsafeStmt):
            s.body = self.rx_block(s.body)
        return s

    # --------------------------------------------------------------- items
    def rx_fn(self, fn, rename=True, extra_tparams=()):
        fn._rp_module = self.cur
        fn._original_name = fn.name
        if rename:
            fn.name = self.scope.declared.get(fn.name, fn.name)
        tparams = tuple(tp.name for tp in fn.tparams) + tuple(extra_tparams)
        outer_tparams, self.tparams = self.tparams, tparams
        for tp in fn.tparams:
            tp.bounds = [self.rewrite_type(b, tparams) if b not in BUILTIN_TYPES else b
                         for b in tp.bounds]
            tp.bounds = [self.scope.visible.get(b, b) for b in tp.bounds]
            self.rx_equalities(tp, tparams)
        for p in fn.params:
            p.ty = self.rewrite_type(p.ty, tparams)
        fn.ret = self.rewrite_type(fn.ret, tparams)
        self.push([p.name for p in fn.params])
        outer_allows, self.allows = self.allows, self.allows + list(fn.allows)
        fn.body = self.rx_block(fn.body)
        self.allows = outer_allows
        self.tparams = outer_tparams
        self.pop()
        return fn

    def rx_equalities(self, tp, names):
        tp.predicates = {subject: [self.rewrite_type(b, names) for b in bounds]
                         for subject, bounds in tp.predicates.items()}
        tp.equalities = [(self.rewrite_type(b, names), item, self.rewrite_type(ty, names))
                         for b, item, ty in tp.equalities]

    def rx_tparams(self, tps):
        names = tuple(tp.name for tp in tps)
        for tp in tps:
            tp.bounds = [self.rewrite_type(b, names) for b in tp.bounds]
            self.rx_equalities(tp, names)

    def rx_item(self, it):
        outer_span, self.item_span = self.item_span, it.span
        outer_tparams, self.tparams = self.tparams, ()
        old_lengths, self.lengths = self.lengths, {}
        for key, expr in getattr(it, "array_lengths", {}).items():
            self.lengths[key] = self.rx_expr(expr)
        it._rp_module = self.cur
        if hasattr(it, "name"):
            it._rp_orig_name = it.name
        if isinstance(it, A.FnDecl):
            self.rx_fn(it, rename=True)
        elif isinstance(it, A.TypeAlias):
            it.name = self.scope.declared.get(it.name, it.name)
            self.rx_tparams(it.tparams)
            it.ty = self.rewrite_type(it.ty, tuple(p.name for p in it.tparams))
        elif isinstance(it, A.StructDecl):
            it.name = self.scope.declared.get(it.name, it.name)
            tps = tuple(tp.name for tp in it.tparams)
            self.rx_tparams(it.tparams)
            it.fields = [(n, self.rewrite_type(t, tps)) for n, t in it.fields]
        elif isinstance(it, A.EnumDecl):
            it.name = self.scope.declared.get(it.name, it.name)
            tps = tuple(tp.name for tp in it.tparams)
            self.rx_tparams(it.tparams)
            it.variants = [
                (vn, [self.rewrite_type(t, tps) for t in ts] if ts is not None else None)
                for vn, ts in it.variants
            ]
        elif isinstance(it, A.TraitDecl):
            it.name = self.scope.declared.get(it.name, it.name)
            self.tparams = tuple(tp.name for tp in it.tparams)
            self.rx_tparams(it.tparams)
            it.supertraits = [self.rewrite_type(b) for b in it.supertraits]
            it.assoc_bounds = {k: [self.rewrite_type(b) for b in bounds]
                               for k, bounds in it.assoc_bounds.items()}
            for meth in it.methods:
                names = tuple(p.name for p in [*it.tparams, *meth.tparams])
                for tp in meth.tparams:
                    tp.bounds = [self.rewrite_type(b, names) for b in tp.bounds]
                    self.rx_equalities(tp, names)
                for p in meth.params:
                    p.ty = self.rewrite_type(p.ty, names)
                meth.ret = self.rewrite_type(meth.ret, names)
                if meth.body is not None:
                    self.push([p.name for p in meth.params])
                    meth.body = self.rx_block(meth.body)
                    self.pop()
        elif isinstance(it, A.ImplBlock):
            tps = tuple(tp.name for tp in it.tparams)
            self.rx_tparams(it.tparams)
            it.target = self.rewrite_type(it.target, tps)
            it.args = [self.rewrite_type(a, tps) for a in it.args]
            it.trait_args = [self.rewrite_type(a, tps) for a in it.trait_args]
            if it.trait_name:
                it.trait_name = self.rewrite_type(it.trait_name)
            it.assoc = {k: self.rewrite_type(v, tps) for k, v in (it.assoc or {}).items()}
            for meth in it.methods:
                self.rx_fn(meth, rename=False, extra_tparams=tps)
        elif isinstance(it, (A.ConstDecl, A.StaticDecl)):
            it.name = self.scope.declared.get(it.name, it.name)
            it.ty = self.rewrite_type(it.ty)
            it.expr = self.rx_expr(it.expr)
        if self.lengths:
            it.array_lengths = self.lengths
        self.lengths = old_lengths
        self.item_span = outer_span
        self.tparams = outer_tparams
        return it

    def flatten(self):
        self.build(self.program.items, (), None, getattr(self.program, "no_std", False))
        self.assign_names()
        self.comparison = ComparisonLibrary(self.declared.values())
        self.process_uses()
        out = []
        for path, m in self.mods.items():
            self.cur = path
            self.scope = m
            self.locals = []
            for u in m.keep_uses:
                u._rp_module = path
                out.append(u)
            for it in m.items:
                out.append(self.rx_item(it))
        if "Ordering" in self.comparison.items:
            self.program.ordering_type = self.comparison.items["Ordering"].name
        self.program.items = list(self.comparison.items.values()) + out + self.block_items
        return self.program


def flatten_program(program: A.Program) -> A.Program:
    def inherit(items, enclosing):
        for item in items:
            levels = enclosing + list(getattr(item, "allows", ()))
            if levels:
                item.allows = levels
            if isinstance(item, A.ModDecl) and item.items:
                inherit(item.items, levels)
            elif isinstance(item, (A.ImplBlock, A.TraitDecl)):
                for method in item.methods:
                    method.allows[:0] = levels
    # External files have been loaded at this point. A parent lint must
    # flow into them without escaping to adjacent modules or other crates.
    inherit(program.items, [])
    return _Flattener(program).flatten()
