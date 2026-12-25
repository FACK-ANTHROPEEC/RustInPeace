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
from .parser import Parser
from .types import visible_from

DEF_ITEMS = (A.FnDecl, A.StructDecl, A.EnumDecl, A.TraitDecl, A.ConstDecl, A.StaticDecl)
BUILTIN_TYPES = {
    "i64", "i8", "i16", "i32", "isize", "u8", "u16", "u32", "usize",
    "f64", "f32", "bool", "char", "str", "String", "Vec", "Option", "Result",
    "OsString", "ArgsOs", "Chars", "Iter", "IntoIter", "Once", "IntoIterator",
    "Self", "fn", "Box", "HashMap", "BTreeMap", "HashSet", "Error",
}

MINI_STD = {
    ("std", "vec"),
    ("std", "vec", "Vec"),
    ("std", "vec", "IntoIter"),
    ("std", "mem"),
    ("std", "mem", "swap"),
    ("std", "mem", "replace"),
    ("std", "iter"),
    ("std", "iter", "once"),
    ("std", "iter", "Once"),
    ("std", "iter", "Iterator"),
    ("std", "iter", "IntoIterator"),
}


# ----------------------------------------------------------------- loading

def _module_dir(file_path: Path) -> Path:
    if file_path.name in ("main.rs", "lib.rs", "mod.rs"):
        return file_path.parent
    return file_path.parent / file_path.stem


def load_program(entry: Path, display: str = None):
    """Load `entry` plus every external `mod foo;` it declares.

    Returns (Program, {file_display: source}, root_display).
    """
    entry = Path(entry)
    sources = {}
    active = []

    def load_file(path: Path, disp: str):
        if disp in active:
            raise CompileError(
                f"circular module file loaded again: `{disp}`",
                span=A.Span(1, 1, 1, 1, disp))
        active.append(disp)
        try:
            source = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise CompileError(f"couldn't read `{disp}`: {exc.strerror} (os error {exc.errno})",
                               span=A.Span(1, 1, 1, 1, disp))
        try:
            tokens = lex(source, disp)
            sources[disp] = source
            program = Parser(tokens).parse_program()
        except CompileError as err:
            _fill_file(err, disp)
            raise
        mdir = _module_dir(path)
        program.items = load_items(program.items, mdir, disp)
        active.pop()
        return program

    def load_items(items, mdir: Path, disp: str):
        out = []
        for item in items:
            if isinstance(item, A.ModDecl):
                if item.items is None:
                    cands = [mdir / f"{item.name}.rs", mdir / item.name / "mod.rs"]
                    found = next((c for c in cands if c.is_file()), None)
                    if found is None:
                        raise CompileError(
                            f"file not found for module `{item.name}`", code="E0583",
                            span=item.span,
                            labels=[Label(item.span, f"module `{item.name}` is declared here", True)],
                            note=f"looked for `{cands[0]}` and `{cands[1]}`")
                    child = load_file(found, str(found))
                    item.items = child.items
                else:
                    item.items = load_items(item.items, mdir / item.name, disp)
            out.append(item)
        return out

    root_display = display or str(entry)
    try:
        program = load_file(entry, str(entry))
    except CompileError as err:
        err.sources = sources
        raise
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

    # ---------------------------------------------------------- build tree
    def build(self, items, path, parent):
        m = _Module(path, parent)
        self.mods[path] = m
        for it in items:
            if isinstance(it, A.ModDecl):
                self.mod_vis[(path, it.name)] = getattr(it, "visibility", "private")
                child = self.build(it.items or [], path + (it.name,), m)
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
        return m

    def assign_names(self):
        for path, m in self.mods.items():
            for name in list(m.declared):
                if path:
                    m.declared[name] = "_rpmod_" + "_".join(path) + "__" + name
                else:
                    m.declared[name] = name
                self.declared[(path, name)] = m.declared[name]

    # -------------------------------------------------------------- lookup
    def _module_ref(self, cur, parts):
        p = list(parts)
        if not p:
            return None
        if p[0] == "crate":
            base = ()
            p = p[1:]
        elif p[0] == "self":
            base = cur
            p = p[1:]
        elif p[0] == "super":
            base = cur
            while p and p[0] == "super":
                base = base[:-1]
                p = p[1:]
        else:
            if p[0] in self.mods[cur].children:
                base = cur
            elif p[0] in self.mods[()].children:
                base = ()
            else:
                return None
        m = base
        for seg in p:
            if seg in self.mods[m].children:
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
        vis = self.mods[cur].visible
        if p[0] in ("crate", "self", "super"):
            base = ()
            if p[0] == "self":
                base = cur
                p = p[1:]
            elif p[0] == "super":
                base = cur
                while p and p[0] == "super":
                    base = base[:-1]
                    p = p[1:]
            else:
                p = p[1:]
        elif p[0] in self.mods[cur].children:
            base = cur
        elif p[0] in self.mods[()].children:
            base = ()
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
        re_tgt = self.reexports.get((m, p[0]))
        if re_tgt is not None:
            return [re_tgt] + p[1:]
        return None

    def _is_std_path(self, parts):
        return parts and parts[0] in ("std", "core", "alloc")

    def process_uses(self):
        # visible = own declared items, plus root items as a lenient fallback
        root_items = self.mods[()].declared
        for path, m in self.mods.items():
            m.visible = dict(m.declared)
            if path:
                for nm, tgt in root_items.items():
                    m.visible.setdefault(nm, tgt)
        for path, m in self.mods.items():
            for u in m.uses:
                parts = list(u.path)
                if self._is_std_path(parts):
                    m.keep_uses.append(u)
                    continue
                if parts and parts[-1] == "*":
                    target = self._module_ref(path, parts[:-1])
                    if target is None:
                        # Local enum glob (`use List::*;` or `use mod_a::List::*;`):
                        # rewrite the enum prefix to its flattened name for the checker.
                        enum_res = self.resolve_parts(path, parts[:-1], u.span)
                        if enum_res is not None and len(enum_res) == 1:
                            m.keep_uses.append(
                                A.UseDecl([enum_res[0], "*"], span=u.span, allows=u.allows)
                            )
                        else:
                            m.keep_uses.append(u)
                        continue
                    for nm, tgt in self.declared.items():
                        if nm[0] == target:
                            iv = self.mods[target].item_vis.get(nm[1], "private")
                            if visible_from(target, iv, path):
                                m.visible.setdefault(nm[1], tgt)
                    continue
                res = self.resolve_parts(path, parts, u.span)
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
                            last_m, rest = (), rest[1:]
                    while rest and rest[0] in self.mods.get(last_m, _Module(())).children:
                        last_m = last_m + (rest[0],)
                        rest = rest[1:]
                    if rest and (last_m, rest[0]) in self.declared:
                        iv = self.mods[last_m].item_vis.get(rest[0], "private")
                        kind_dir = self.mods[last_m].item_kind.get(rest[0], "item")
                        if iv in ("private", "self"):
                            raise CompileError(
                                f"`{rest[0]}` is private, and cannot be re-exported",
                                code="E0364", span=u.span,
                                labels=[Label(u.span, "private item cannot be re-exported", True)],
                                note=f"consider marking `{rest[0]}` as `pub` in the imported module")
                    self.reexports[(path, bind)] = res[0]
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
        if isinstance(p, A.PatPath):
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
        if isinstance(e, A.Ident):
            if not self.is_local(e.name):
                tgt = self.mods[self.cur].visible.get(e.name)
                if tgt is not None and tgt != e.name:
                    return A.Ident(tgt, span=e.span)
                if self.cur and e.name in self.mods[self.cur].declared:
                    return A.Ident(self.mods[self.cur].declared[e.name], span=e.span)
            return e
        if isinstance(e, A.Path):
            res = self.resolve_parts(self.cur, e.parts, e.span)
            if res is not None:
                if len(res) == 1:
                    return A.Ident(res[0], span=e.span)
                return A.Path(res, span=e.span)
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
            e.recv = self.rx_expr(e.recv)
            e.args = [self.rx_expr(a) for a in e.args]
            if e.turbofish:
                e.turbofish = [self.rewrite_type(t) for t in e.turbofish]
        elif isinstance(e, A.Field):
            e.recv = self.rx_expr(e.recv)
        elif isinstance(e, A.Index):
            e.recv = self.rx_expr(e.recv)
            e.index = self.rx_expr(e.index)
        elif isinstance(e, A.Macro):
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
        elif isinstance(e, A.TryExpr):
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
            if s.pat is not None and s.name is None:
                self._bind_letpat(s.pat)
            elif s.name:
                self.bind([s.name])
            return s
        if isinstance(s, A.ExprStmt):
            s.expr = self.rx_expr(s.expr)
        elif isinstance(s, A.Return):
            s.expr = self.rx_expr(s.expr)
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

    def _bind_letpat(self, p):
        if isinstance(p, A.LetPat):
            if p.name:
                self.bind([p.name])
            for x in (p.items or []):
                self._bind_letpat(x)

    # --------------------------------------------------------------- items
    def rx_fn(self, fn, rename=True, extra_tparams=()):
        fn._rp_module = self.cur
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
        it._rp_module = self.cur
        if hasattr(it, "name"):
            it._rp_orig_name = it.name
        if isinstance(it, A.FnDecl):
            return self.rx_fn(it, rename=True)
        if isinstance(it, A.StructDecl):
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
        if len(self.mods) == 1:
            return self.program
        self.assign_names()
        self.process_uses()
        out = []
        for path, m in self.mods.items():
            self.cur = path
            self.locals = []
            for u in m.keep_uses:
                out.append(u)
            for it in m.items:
                out.append(self.rx_item(it))
        self.program.items = out
        return self.program


def flatten_program(program: A.Program) -> A.Program:
    return _Flattener(program).flatten()
