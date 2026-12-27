"""Multi-file `mod` loading and flattening for Cargo-style crates.

Rust modules are namespaces; the checker and codegen here use flat symbol
tables.  This pass loads `mod name;` files relative to the declaring file,
then flattens every module item into a unique flat name (`_rpmod_a__b__name`)
and rewrites references, types and `use` imports to match.  Good enough for
real multi-file programs without pretending to be rustc's name resolution.
"""
from pathlib import Path

from . import ast_nodes as A
from .diagnostics import CompileError, Label
from .lexer import lex
from .macro_expand import expand_macros
from .parser import Parser
from .types import visible_from
from .mini_std import MINI_STD, import_name, type_name
from .comparison import ComparisonLibrary, ORDERING_METHODS

DEF_ITEMS = (A.FnDecl, A.TypeAlias, A.StructDecl, A.EnumDecl, A.TraitDecl, A.ConstDecl, A.StaticDecl)
BUILTIN_TYPES = {
    "i64", "i8", "i16", "i32", "isize", "u8", "u16", "u32", "usize",
    "f64", "f32", "bool", "char", "str", "String", "Vec", "Option", "Result",
    "OsString", "ArgsOs", "Chars", "Iter", "IntoIter", "Once", "IntoIterator",
    "Self", "fn", "Box", "HashMap", "BTreeMap", "HashSet", "Error",
}

# ----------------------------------------------------------------- loading

def parse_source(source: str, filename: str, *, config=None, source_index=0, read_asset=None):
    """Feed expanded tokens directly to the parser, retaining source spans."""
    tokens = lex(source, filename)
    try:
        if "macro_rules" in source:
            tokens = expand_macros(tokens)
        parser = Parser(tokens, config=config, source_index=source_index, read_asset=read_asset)
        return parser.parse_program()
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


def load_program(entry: Path, display: str = None, *, config=None, source_offset=0):
    """Load `entry` plus every external `mod foo;` it declares.

    Returns (Program, {file_display: source}, root_display).
    """
    entry = Path(entry)
    sources = {}
    assets = {}
    active = []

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
        try:
            sources[disp] = source
            program = parse_source(source, disp, config=config, source_index=source_offset + len(sources),
                                   read_asset=asset_reader(path, assets))
        except CompileError as err:
            _fill_file(err, disp)
            raise
        program.items = load_items(program.items, mdir, path.parent)
        active.pop()
        return program

    def load_items(items, mdir: Path, path_base: Path):
        out = []
        for item in items:
            if isinstance(item, A.ModDecl):
                explicit = item.source_path
                if item.items is None and explicit is not None:
                    # A renamed external file behaves like a mod.rs. Its own
                    # external submodules live alongside the selected file.
                    selected = path_base / explicit
                    item.items = load_file(selected, str(selected), selected.parent).items
                elif item.items is None:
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
                    child = load_file(found[0], str(found[0]), mdir / item.name)
                    item.items = child.items
                else:
                    directory = mdir / item.name if explicit is None else path_base / explicit
                    item.items = load_items(item.items, directory, directory)
            out.append(item)
        return out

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
        self.items = []          # non-module, non-module-use items
        self.uses = []           # original UseDecls
        self.keep_uses = []      # mini-std uses left for the checker
        self.declared = {}       # local name -> flat mangled name
        self.visible = {}        # local lookup name -> flat target
        self.item_vis = {}       # local item name -> visibility string
        self.item_kind = {}      # local item name -> rustc-style kind


class _Flattener:
    def __init__(self, program: A.Program):
        self.program = program
        self.mods = {}
        self.declared = {}
        self.mod_vis = {}        # (parent_path, child_name) -> visibility
        self.reexports = {}      # (module_path, bind_name) -> flat target
        self.locals = []
        self.cur = ()
        self.external = getattr(program, "external_crates", ())
        self.extern_prelude = getattr(program, "extern_prelude", {})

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
    def build(self, items, path, parent):
        m = _Module(path, parent)
        self.mods[path] = m
        for it in items:
            self._scope_visibility(path, it)
            if isinstance(it, A.ModDecl):
                self.mod_vis[(path, it.name)] = getattr(it, "visibility", "private")
                child = self.build(it.items or [], path + (it.name,), m)
                if path or it.name not in self.external or not self.extern_prelude:
                    m.children[it.name] = child
            elif isinstance(it, A.UseDecl):
                m.uses.append(it)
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
        return m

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
        if p[0] in self.mods[cur].module_aliases:
            base = self.mods[cur].module_aliases[p.pop(0)]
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

    def resolve_parts(self, cur, parts, span=None):
        """Rewrite an item path like `crate::math::add` -> flat name list."""
        p = list(parts)
        if not p:
            return None
        comparison = self.comparison.resolve(self.mods[cur], p)
        if comparison:
            return comparison
        vis = self.mods[cur].visible
        if p[0] in self.mods[cur].module_aliases:
            base = self.mods[cur].module_aliases[p.pop(0)]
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
        if item.path[-1] != "*":
            local = import_name(item)
            if local in module.std_names and not local.startswith("_:"):
                raise CompileError(f"the name `{local}` is defined multiple times",
                                   code="E0252", span=item.span)
            if local in module.declared:
                raise CompileError(f"the name `{local}` is defined multiple times",
                                   code="E0255", span=item.span)
            module.std_names[local] = item
        module.keep_uses.append(item)

    def _bind_variant(self, module, use, parts):
        if len(parts) != 2 or parts[0] not in self.enum_variants:
            return False
        variants = self.enum_variants[parts[0]]
        if parts[1] == "*":
            for v in variants:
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
                if self._is_std_path(use.path) and not self.comparison.bind(module, use):
                    self._save_std_use(module, use)
        # Resolve package library re-exports before importing them into a
        # binary or integration target, regardless of file declaration order.
        order = sorted(self.mods.items(), key=lambda pair: not self._root(pair[0]))
        for path, m in order:
            for u in m.uses:
                parts = list(u.path)
                if self._is_std_path(parts) or self.comparison.bind(m, u):
                    continue
                if parts and parts[-1] == "*":
                    target = self._module_ref(path, parts[:-1])
                    if target is None:
                        # Local enum glob (`use List::*;` or `use mod_a::List::*;`):
                        # rewrite the enum prefix to its flattened name for the checker.
                        enum_res = self.resolve_parts(path, parts[:-1], u.span)
                        if enum_res is not None and len(enum_res) == 1:
                            if not self._bind_variant(m, u, [enum_res[0], "*"]):
                                m.keep_uses.append(u)
                        else:
                            m.keep_uses.append(u)
                        continue
                    exported = {name: (flat, self.mods[target].item_vis[name])
                                for name, flat in self.mods[target].declared.items()}
                    exported.update({name: info for (module, name), info in self.reexports.items()
                                     if module == target})
                    for name, (tgt, iv) in exported.items():
                        if visible_from(target, iv, path):
                            m.visible.setdefault(name, tgt)
                            if u.visibility != "private" and iv == "pub":
                                self.reexports[(path, name)] = (tgt, u.visibility)
                    continue
                module = self._module_ref(path, parts)
                if module is not None:
                    m.module_aliases[u.alias or parts[-1]] = module
                    continue
                res = self.resolve_parts(path, parts, u.span)
                if res and self._bind_variant(m, u, res):
                    continue
                if res and self._is_std_path(res):
                    u.alias = u.alias or parts[-1]
                    u.path = res
                    self._save_std_use(m, u)
                    continue
                if res is None or len(res) != 1:
                    # leave it for the checker (std-like or unsupported path)
                    m.keep_uses.append(u)
                    continue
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

    # ---------------------------------------------------------- type strings
    def rewrite_type(self, t, tparams=()):
        if not t:
            return t
        m = self.mods[self.cur]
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
            if c.isalpha() or c == "_":
                j = i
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
                chain = "::".join(segs)
                rewritten = self._rewrite_type_chain(segs, tparams)
                if rewritten is not None:
                    out.append(rewritten)
                else:
                    out.append(t[i:end])
                i = end
                continue
            out.append(c)
            i += 1
        return "".join(out)

    def _rewrite_type_chain(self, segs, tparams):
        m = self.mods[self.cur]
        if segs[0] in tparams:
            return None
        item = m.std_names.get(segs[0])
        path = tuple(item.path) + tuple(segs[1:]) if item else tuple(segs)
        canonical = type_name(path)
        if canonical and path[:2] != ("std", "cmp"):
            # Preserve qualification through type-alias expansion if a local
            # alias uses the same spelling, e.g. type Result<T> = std::result::Result<...>.
            if canonical in m.declared and not item:
                return "::".join(path)
            if item:
                item.type_used = True
            return canonical
        if len(segs) == 1:
            nm = segs[0]
            if nm in tparams:
                return nm
            if nm in m.visible:
                return m.visible[nm]
            return None
        if segs[0] in tparams:
            return None
        res = self.resolve_parts(self.cur, segs)
        if res is not None:
            return "::".join(res)
        if segs[0] in m.visible:
            return "::".join([m.visible[segs[0]]] + segs[1:])
        return None

    # ------------------------------------------------------------- scopes
    def push(self, names=()):
        self.locals.append(set(names))

    def pop(self):
        self.locals.pop()

    def bind(self, names):
        if self.locals:
            self.locals[-1].update(n for n in names if n)

    def is_local(self, name):
        return any(name in s for s in self.locals)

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
            variant = self.mods[self.cur].variant_paths.get(p.name)
            if variant:
                return A.PatPath(list(variant), [], span=p.span)
        if isinstance(p, A.PatPath):
            if len(p.parts) == 1 and p.parts[0] in self.mods[self.cur].variant_paths:
                p.parts = list(self.mods[self.cur].variant_paths[p.parts[0]])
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
        if isinstance(e, (A.Ident, A.Path, A.StructLit)) and e.turbofish:
            e.turbofish = [self.rewrite_type(t) for t in e.turbofish]
        if isinstance(e, A.Path) and e.owner_args:
            e.owner_args = [self.rewrite_type(t) for t in e.owner_args]
        if isinstance(e, A.Ident):
            if not self.is_local(e.name):
                variant = self.mods[self.cur].variant_paths.get(e.name)
                if variant:
                    return A.Path(list(variant), span=e.span)
                tgt = self.mods[self.cur].visible.get(e.name)
                if tgt is not None and tgt != e.name:
                    return A.Ident(tgt, span=e.span, turbofish=e.turbofish)
                if self.cur and e.name in self.mods[self.cur].declared:
                    return A.Ident(self.mods[self.cur].declared[e.name], span=e.span, turbofish=e.turbofish)
            return e
        if isinstance(e, A.Path):
            res = self.resolve_parts(self.cur, e.parts, e.span)
            if res is not None:
                if len(res) == 1:
                    return A.Ident(res[0], span=e.span, turbofish=e.turbofish)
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
                e.format_scope = self.mods[self.cur].visible
            if isinstance(e, A.Macro) and e.name == "matches":
                e.args = [self.rx_expr(e.args[0]), self.rx_pat(e.args[1])]
            else:
                e.args = [self.rx_expr(a) for a in e.args]
        elif isinstance(e, A.StructLit):
            segs = e.name.split("::")
            res = self.resolve_parts(self.cur, segs, e.span)
            if res is not None:
                e.name = "::".join(res)
            else:
                if e.name in self.mods[self.cur].visible:
                    e.name = self.mods[self.cur].visible[e.name]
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
    def rx_block(self, b):
        if b is None:
            return None
        self.push()
        b.stmts = [self.rx_stmt(s) for s in b.stmts]
        if b.tail is not None:
            b.tail = self.rx_expr(b.tail)
        self.pop()
        return b

    def rx_stmt(self, s):
        if isinstance(s, A.Let):
            if s.ty:
                s.ty = self.rewrite_type(s.ty)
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
            fn.name = self.mods[self.cur].declared.get(fn.name, fn.name)
        tparams = tuple(tp.name for tp in fn.tparams) + tuple(extra_tparams)
        for tp in fn.tparams:
            tp.bounds = [self.rewrite_type(b, tparams) if b not in BUILTIN_TYPES else b
                         for b in tp.bounds]
            tp.bounds = [self.mods[self.cur].visible.get(b, b) for b in tp.bounds]
        for p in fn.params:
            p.ty = self.rewrite_type(p.ty, tparams)
        fn.ret = self.rewrite_type(fn.ret, tparams)
        self.push([p.name for p in fn.params])
        fn.body = self.rx_block(fn.body)
        self.pop()
        return fn

    def rx_tparams(self, tps):
        for tp in tps:
            tp.bounds = [self.mods[self.cur].visible.get(b, b) for b in tp.bounds]

    def rx_item(self, it):
        for key, expr in getattr(it, "array_lengths", {}).items():
            it.array_lengths[key] = self.rx_expr(expr)
        it._rp_module = self.cur
        if hasattr(it, "name"):
            it._rp_orig_name = it.name
        if isinstance(it, A.FnDecl):
            return self.rx_fn(it, rename=True)
        if isinstance(it, A.TypeAlias):
            it.name = self.mods[self.cur].declared.get(it.name, it.name)
            self.rx_tparams(it.tparams)
            it.ty = self.rewrite_type(it.ty, tuple(p.name for p in it.tparams))
        elif isinstance(it, A.StructDecl):
            it.name = self.mods[self.cur].declared.get(it.name, it.name)
            tps = tuple(tp.name for tp in it.tparams)
            self.rx_tparams(it.tparams)
            it.fields = [(n, self.rewrite_type(t, tps)) for n, t in it.fields]
        elif isinstance(it, A.EnumDecl):
            it.name = self.mods[self.cur].declared.get(it.name, it.name)
            tps = tuple(tp.name for tp in it.tparams)
            self.rx_tparams(it.tparams)
            it.variants = [
                (vn, [self.rewrite_type(t, tps) for t in ts] if ts is not None else None)
                for vn, ts in it.variants
            ]
        elif isinstance(it, A.TraitDecl):
            it.name = self.mods[self.cur].declared.get(it.name, it.name)
            for sup in getattr(it, "supertraits", []) or []:
                pass
            it.supertraits = [
                self.mods[self.cur].visible.get(b, b) for b in (getattr(it, "supertraits", []) or [])
            ]
            for meth in it.methods:
                for p in meth.params:
                    p.ty = self.rewrite_type(p.ty)
                meth.ret = self.rewrite_type(meth.ret)
                if meth.body is not None:
                    self.push([p.name for p in meth.params])
                    meth.body = self.rx_block(meth.body)
                    self.pop()
        elif isinstance(it, A.ImplBlock):
            tps = tuple(tp.name for tp in it.tparams)
            self.rx_tparams(it.tparams)
            it.target = self.rewrite_type(it.target, tps)
            it.args = [self.rewrite_type(a, tps) for a in it.args]
            if it.trait_name:
                it.trait_name = self.rewrite_type(it.trait_name)
            it.assoc = {k: self.rewrite_type(v, tps) for k, v in (it.assoc or {}).items()}
            for meth in it.methods:
                self.rx_fn(meth, rename=False, extra_tparams=tps)
        elif isinstance(it, (A.ConstDecl, A.StaticDecl)):
            it.name = self.mods[self.cur].declared.get(it.name, it.name)
            it.ty = self.rewrite_type(it.ty)
            it.expr = self.rx_expr(it.expr)
        elif isinstance(it, A.UseDecl):
            pass
        return it

    def flatten(self):
        self.build(self.program.items, (), None)
        self.assign_names()
        self.comparison = ComparisonLibrary(self.declared.values())
        self.process_uses()
        out = []
        for path, m in self.mods.items():
            self.cur = path
            self.locals = []
            for u in m.keep_uses:
                u._rp_module = path
                out.append(u)
            for it in m.items:
                out.append(self.rx_item(it))
        if "Ordering" in self.comparison.items:
            self.program.ordering_type = self.comparison.items["Ordering"].name
        self.program.items = list(self.comparison.items.values()) + out
        return self.program


def flatten_program(program: A.Program) -> A.Program:
    return _Flattener(program).flatten()
