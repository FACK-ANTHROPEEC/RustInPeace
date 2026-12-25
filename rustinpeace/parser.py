"""Hand-written recursive-descent parser for the rustinpeace Rust subset.

Yes, a hand-written recursive descent parser -- because that is how the real
ones (rustc, ruff, rustpython) do it, and because it gives us nice spans for
the diagnostics.
"""
from . import ast_nodes as A
from .diagnostics import CompileError, Label
from .lexer import Token

UNSUPPORTED_ITEMS = {}

# All 12 integer widths (i8..i128, isize, u8..u128, usize) and f32/f64 are
# preserved directly in the AST (no longer collapsed to i64/f64).
PRIM_ALIASES = {}


_NUM_SUFFIXES = (
    "usize", "isize", "u128", "i128", "u64", "i64",
    "u32", "i32", "u16", "i16", "u8", "i8", "f32", "f64",
)


def _num_suffix(text: str) -> str:
    for suf in _NUM_SUFFIXES:
        if text.endswith(suf):
            return suf
    return ""


def _span(a, b=None):
    b = b or a
    return A.Span(a.line, a.col, b.end_line, b.end_col, getattr(a, "file", ""))


class Parser:
    def __init__(self, tokens):
        self.toks = tokens
        self.i = 0
        self.in_index = 0

    # ------------------------------------------------------------- utilities
    def peek(self, k=0):
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def at(self, kind):
        return self.peek().kind == kind

    def eat(self, kind=None):
        t = self.peek()
        if kind is not None and t.kind != kind:
            self.error(f"expected `{kind}`, found `{_show(t)}`", t)
        self.i += 1
        return t

    def expect(self, kind):
        return self.eat(kind)

    def error(self, msg, tok=None):
        tok = tok or self.peek()
        raise CompileError(msg, span=tok.span)

    def parse_visibility(self):
        """Parse an optional visibility modifier.

        Returns one of `"private"`, `"pub"`, `"crate"`, `"super"`, `"self"`,
        or `"in:<path>"` for `pub(in path)`."""
        if not self.at("PUB"):
            return "private"
        self.eat("PUB")
        if not self.at("("):
            return "pub"
        self.eat("(")
        parts = []
        depth = 1
        while not self.at("EOF"):
            tok = self.eat()
            if tok.kind == "(":
                depth += 1
            elif tok.kind == ")":
                depth -= 1
                if depth == 0:
                    break
            parts.append(tok.text)
        inner = "".join(parts).strip()
        if inner == "crate":
            return "crate"
        if inner == "super":
            return "super"
        if inner == "self":
            return "self"
        if inner.startswith("in"):
            return "in:" + inner[2:].strip()
        return "pub"

    # -------------------------------------------------------------- program
    def parse_program(self):
        return A.Program(self.parse_items("EOF"))

    def parse_items(self, stop):
        items = []
        while not self.at(stop):
            vis = self.parse_visibility()
            attrs = self.parse_attrs()
            derives, allows = attrs["derives"], attrs["allows"]
            vis2 = self.parse_visibility()
            if vis2 != "private":
                vis = vis2
            t = self.peek()
            if t.kind == "FN":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.append(self.parse_fn(allows=allows, visibility=vis))
            elif t.kind == "STRUCT":
                items.append(self.parse_struct(derives, allows, visibility=vis))
            elif t.kind == "ENUM":
                items.append(self.parse_enum(derives, allows, visibility=vis))
            elif t.kind == "IMPL":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.append(self.parse_impl(allows=allows))
            elif t.kind == "TRAIT":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.append(self.parse_trait(allows=allows, visibility=vis))
            elif t.kind == "USE":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.extend(self.parse_use(allows=allows, visibility=vis))
            elif t.kind == "CONST":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                if self.peek(1).kind == "FN":
                    items.append(self.parse_fn(allows=allows, visibility=vis))
                else:
                    items.append(self.parse_const(allows=allows, visibility=vis))
            elif t.kind == "STATIC":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.append(self.parse_static(allows=allows, visibility=vis))
            elif t.kind == "MOD":
                items.append(self.parse_mod(allows=allows, visibility=vis))
            elif t.kind == "EXTERN":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.append(self.parse_extern_crate(allows=allows))
            elif t.kind == "IDENT" and t.text == "macro_rules" and self.peek(1).kind == "!":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.append(self.parse_macro_rules(attrs=allows))
            elif t.kind in UNSUPPORTED_ITEMS:
                raise CompileError(UNSUPPORTED_ITEMS[t.kind], span=t.span)
            else:
                self.error(
                    f"expected item (fn, struct, enum, impl, trait, const, static, use, mod, extern crate), found `{_show(t)}`", t)
        return items

    def _read_balanced_delim(self):
        pairs = {"(": ")", "[": "]", "{": "}"}
        open_tok = self.peek()
        if open_tok.kind not in pairs:
            self.error(f"expected delimiter (`(`, `[`, or `{{`), found `{_show(open_tok)}`", open_tok)
        close_kind = pairs[open_tok.kind]
        self.eat()
        stack = [close_kind]
        inner = []
        while not self.at("EOF"):
            tok = self.peek()
            if tok.kind in pairs:
                stack.append(pairs[tok.kind])
                inner.append(self.eat())
            elif tok.kind == stack[-1]:
                stack.pop()
                if not stack:
                    close_tok = self.eat()
                    return open_tok, inner, close_tok
                inner.append(self.eat())
            elif tok.kind in (")", "]", "}"):
                self.error(f"unexpected closing delimiter `{_show(tok)}`, expected `{stack[-1]}`", tok)
            else:
                inner.append(self.eat())
        self.error(f"unclosed delimiter `{_show(open_tok)}`", open_tok)

    def parse_macro_rules(self, attrs=None):
        start = self.eat("IDENT")  # `macro_rules`
        self.eat("!")
        name = self.eat("IDENT")
        outer_open, _unused, _outer_close = (None, None, None)
        pairs = {"(": ")", "[": "]", "{": "}"}
        outer_open = self.peek()
        if outer_open.kind not in pairs:
            self.error(f"expected delimiter (`(`, `[`, or `{{`), found `{_show(outer_open)}`", outer_open)
        close_kind = pairs[outer_open.kind]
        self.eat()
        rules = []
        while not self.at(close_kind):
            if self.at("EOF"):
                self.error(f"unclosed `macro_rules! {name.text}` delimiter `{_show(outer_open)}`", outer_open)
            pat_open, pat_tokens, _pat_close = self._read_balanced_delim()
            self.expect("=>")
            _body_open, body_tokens, body_close = self._read_balanced_delim()
            rules.append({
                "pattern": pat_tokens,
                "body": body_tokens,
                "span": _span(pat_open, body_close),
            })
            if self.at(";"):
                self.eat(";")
            elif not self.at(close_kind):
                # In Rust, semicolons separate arms unless it's the final arm.
                self.error(f"expected `;` or `{close_kind}`, found `{_show(self.peek())}`", self.peek())
        outer_close = self.eat(close_kind)
        if close_kind != "}" and self.at(";"):
            outer_close = self.eat(";")
        return A.MacroRules(
            name=name.text,
            rules=rules,
            span=_span(start, outer_close),
            attrs=list(attrs or []),
        )

    def parse_extern_crate(self, allows=None):
        start = self.expect("EXTERN")
        self.expect("CRATE")
        name = self.expect("IDENT").text
        alias = None
        if self.at("AS"):
            self.eat("AS")
            alias = self.expect("IDENT").text
        semi = self.expect(";")
        return A.ExternCrate(name, alias=alias, span=_span(start, semi),
                             allows=list(allows or []))

    def parse_mod(self, allows=None, visibility="private"):
        start = self.expect("MOD")
        name_tok = self.expect("IDENT")
        if self.at(";"):
            self.eat(";")
            return A.ModDecl(name_tok.text, None, span=_span(start), visibility=visibility)
        self.expect("{")
        items = self.parse_items("}")
        close = self.expect("}")
        return A.ModDecl(name_tok.text, items, span=_span(start, close), visibility=visibility)

    # Attributes accepted as no-ops (optimizer/lint hints that do not affect semantics here).
    HINT_ATTRS = frozenset(("inline", "cold", "must_use", "doc", "cfg", "test"))

    def parse_attrs(self):
        """Parse any `#[name]`, `#[name(a, b, ...)]` or `#[name = "val"]` attributes.

        Returns {"derives": [...], "allows": [...], "attrs": [Attr, ...]}."""
        raw = []
        while self.at("#"):
            start = self.eat("#")
            self.expect("[")
            attr_tok = self.expect("IDENT")
            attr = attr_tok.text
            args = []
            value = None
            if self.at("="):
                self.eat("=")
                tok = self.peek()
                if tok.kind in ("STR", "INT", "FLOAT", "CHAR", "IDENT"):
                    value = self.eat(tok.kind).value if tok.kind != "IDENT" else self.eat("IDENT").text
                else:
                    self.error("expected literal value after `=` in attribute")
            elif self.at("("):
                self.eat("(")
                if not self.at(")"):
                    while True:
                        args.append(self.expect("IDENT").text)
                        if self.at(","):
                            self.eat(",")
                            if self.at(")"):
                                break
                            continue
                        break
                self.expect(")")
            self.expect("]")
            raw.append(A.Attr(attr, args, value, span=_span(start)))
        return self._apply_attrs(raw)

    def _apply_attrs(self, raw):
        derives = []
        allows = []
        for a in raw:
            if a.name == "derive":
                if not a.args and a.value is None:
                    raise CompileError(
                        f"attribute `{a.name}` needs arguments, e.g. `#[{a.name}(...)]`",
                        span=a.span)
                for nm in a.args:
                    if nm not in ("Debug", "Clone", "Copy", "PartialEq", "Eq"):
                        raise CompileError(
                            f"cannot find derive macro `{nm}` in this scope",
                            code="E0425", span=a.span,
                            labels=[Label(a.span, "not a derive known to this compiler", True)],
                            note="this compiler only knows `Debug`, `Clone`, `Copy`, `PartialEq` and `Eq` (Eq implies PartialEq, Copy implies Clone)")
                    if nm == "Eq" and "PartialEq" not in derives:
                        derives.append("PartialEq")
                    if nm == "Copy" and "Clone" not in derives:
                        derives.append("Clone")
                    if nm not in derives:
                        derives.append(nm)
            elif a.name == "allow":
                if not a.args and a.value is None:
                    raise CompileError(
                        f"attribute `{a.name}` needs arguments, e.g. `#[{a.name}(...)]`",
                        span=a.span)
                for nm in a.args:
                    if nm not in allows:
                        allows.append(nm)
            elif a.name in self.HINT_ATTRS:
                continue
            else:
                raise CompileError(
                    f"cannot find attribute `{a.name}` in this scope", span=a.span,
                    note="this compiler only knows `#[derive(...)]` and `#[allow(...)]`")
        return {"derives": derives, "allows": allows, "attrs": raw}

    # ---------------------------------------------------------------- types
    def parse_type(self):
        if self.at("!"):
            self.eat("!")
            return "!"
        if self.at("["):
            self.eat("[")
            elem = self.parse_type()
            if self.at("]"):
                # unsized slice type `[T]` / `[_]` (only behind a reference)
                self.eat("]")
                return f"[{elem}]"
            self.expect(";")
            if self.at("INT"):
                n = str(self.expect("INT").value)
            else:
                # const name as array length, e.g. `[Planet; N_BODIES]`
                n = self.expect("IDENT").text
            self.expect("]")
            return f"[{elem};{n}]"
        if self.at("&"):
            self.eat("&")
            if self.at("LIFETIME"):
                self.eat("LIFETIME")   # erased: no lifetime checking
            if self.at("MUT"):
                self.eat("MUT")
                inner = self.parse_type()
                return "&mut " + inner
            inner = self.parse_type()
            return "&" + inner
        if self.at("SELFTYPE"):
            self.eat("SELFTYPE")
            if self.at("::"):
                self.eat("::")
                return "Self::" + self.expect("IDENT").text
            return "Self"
        if self.at("("):
            self.eat("(")
            if self.at(")"):
                self.eat(")")
                return "()"
            items = [self.parse_type()]
            trailing = False
            while self.at(","):
                self.eat(",")
                if self.at(")"):
                    trailing = True
                    break
                items.append(self.parse_type())
            if len(items) == 1 and not trailing:
                self.error("expected `,`, found `)` (a single-element tuple type is written `(T,)`)")
            self.expect(")")
            return "(" + ",".join(items) + ")"
        if self.at("FN"):
            self.eat("FN")
            self.expect("(")
            args = []
            if not self.at(")"):
                args.append(self.parse_type())
                while self.at(","):
                    self.eat(",")
                    if self.at(")"):
                        break
                    args.append(self.parse_type())
            self.expect(")")
            ret = "()"
            if self.at("->"):
                self.eat("->")
                ret = self.parse_type()
            return f"fn({','.join(args)})->{ret}"
        if self.peek().text == "dyn" and not self.at("<"):
            self.eat("IDENT")
            first = self.expect("IDENT").text
            segs = [first]
            while self.at("::"):
                self.eat("::")
                segs.append(self.expect("IDENT").text)
            name = PRIM_ALIASES.get(first, first) if len(segs) == 1 else "::".join(segs)
            return "dyn " + name
        first = self.expect("IDENT").text
        segs = [first]
        while self.at("::"):
            self.eat("::")
            segs.append(self.expect("IDENT").text)
        if len(segs) == 1:
            name = PRIM_ALIASES.get(first, first)
        else:
            name = "::".join(segs)
        if self.at("<"):
            self.eat("<")
            args = []
            while not self.at(">"):
                if self.at("LIFETIME"):
                    self.eat("LIFETIME")
                else:
                    args.append(self.parse_type())
                if self.at(","):
                    self.eat(",")
                    continue
                break
            self.expect(">")
            if not args:
                return name
            return f"{name}<{','.join(args)}>"
        return name

    def parse_tparams(self):
        """`<T, U: Copy + Clone>` -> list[TypeParam]; empty if no `<`."""
        if not self.at("<"):
            return []
        self.eat("<")
        out = []
        while True:
            if self.at("LIFETIME"):
                # lifetime parameters (`<'a, T>`) are accepted and erased
                self.eat("LIFETIME")
                if self.at(":"):
                    self.eat(":")
                    while self.at("LIFETIME") or self.at("IDENT"):
                        self.eat()
                        if self.at("+"):
                            self.eat("+")
                            continue
                        break
                if self.at(","):
                    self.eat(",")
                    if self.at(">"):
                        break
                    continue
                break
            name_tok = self.expect("IDENT")
            bounds = []
            if self.at(":"):
                self.eat(":")
                while True:
                    b_tok = self.expect("IDENT")
                    bname = b_tok.text
                    while self.at("::"):
                        self.eat("::")
                        bname = self.expect("IDENT").text
                    if self.at("("):
                        self.eat("(")
                        bargs = []
                        if not self.at(")"):
                            bargs.append(self.parse_type())
                            while self.at(","):
                                self.eat(",")
                                if self.at(")"):
                                    break
                                bargs.append(self.parse_type())
                        self.expect(")")
                        if self.at("->"):
                            self.eat("->")
                            bname = f"{bname}({','.join(bargs)})->{self.parse_type()}"
                        else:
                            bname = f"{bname}({','.join(bargs)})"
                    bounds.append(bname)
                    if self.at("+"):
                        self.eat("+")
                        continue
                    break
            out.append(A.TypeParam(name_tok.text, bounds, span=_span(name_tok)))
            if self.at(","):
                self.eat(",")
                if self.at(">"):
                    break
                continue
            break
        self.expect(">")
        return out

    # ------------------------------------------------------------------- const / static
    def parse_const(self, allows=None, visibility="private"):
        start = self.expect("CONST")
        name = self.expect("IDENT").text
        self.expect(":")
        ty = self.parse_type()
        self.expect("=")
        expr = self.parse_expr()
        self.expect(";")
        return A.ConstDecl(name, ty, expr, span=_span(start), allows=list(allows or []),
                           visibility=visibility)

    def parse_static(self, allows=None, visibility="private"):
        start = self.expect("STATIC")
        mutable = False
        if self.at("MUT"):
            self.eat("MUT")
            mutable = True
        name = self.expect("IDENT").text
        self.expect(":")
        ty = self.parse_type()
        self.expect("=")
        expr = self.parse_expr()
        self.expect(";")
        return A.StaticDecl(name, ty, expr, mutable=mutable, span=_span(start),
                            allows=list(allows or []), visibility=visibility)

    # ------------------------------------------------------------------- fn
    def parse_fn(self, allows=None, visibility="private"):
        start = self.peek()
        is_const = False
        if self.at("CONST"):
            self.eat("CONST")
            is_const = True
        self.expect("FN")
        name = self.expect("IDENT").text
        tparams = self.parse_tparams()
        self.expect("(")
        params = []
        if not self.at(")"):
            while True:
                params.append(self.parse_param())
                if self.at(","):
                    self.eat(",")
                    if self.at(")"):
                        break
                    continue
                break
        self.expect(")")
        ret = "()"
        if self.at("->"):
            self.eat("->")
            ret = self.parse_type()
        tparams = self.parse_where(tparams)
        body = self.parse_block()
        return A.FnDecl(name, params, ret, body, span=_span(start), tparams=tparams,
                        allows=list(allows or []), is_const=is_const, visibility=visibility)

    def parse_where(self, tparams):
        """Optional `where T: Bound + ..., F: Fn(T) -> T` clause after the return type."""
        if not (self.at("IDENT") and self.peek().text == "where"):
            return tparams
        self.eat("IDENT")
        while not self.at("{") and not self.at(";") and not self.at("EOF"):
            name = self.expect("IDENT").text
            self.expect(":")
            bounds = []
            while True:
                b = self.expect("IDENT").text
                while self.at("::"):
                    self.eat("::")
                    b = b + "::" + self.expect("IDENT").text
                if self.at("("):
                    self.eat("(")
                    bargs = []
                    if not self.at(")"):
                        bargs.append(self.parse_type())
                        while self.at(","):
                            self.eat(",")
                            if self.at(")"):
                                break
                            bargs.append(self.parse_type())
                    self.expect(")")
                    if self.at("->"):
                        self.eat("->")
                        b = f"{b}({','.join(bargs)})->{self.parse_type()}"
                    else:
                        b = f"{b}({','.join(bargs)})"
                bounds.append(b)
                if self.at("+"):
                    self.eat("+")
                    continue
                break
            for tp in tparams:
                if tp.name == name:
                    for b in bounds:
                        if b not in tp.bounds:
                            tp.bounds.append(b)
            if self.at(","):
                self.eat(",")
                continue
            break
        return tparams

    def parse_param(self):
        start = self.peek()
        is_ref = False
        mut = False
        if self.at("&"):
            self.eat("&")
            is_ref = True
            if self.at("MUT"):
                self.eat("MUT")
                mut = True
        elif self.at("MUT"):
            self.eat("MUT")
            mut = True
        if self.at("SELF"):
            tok = self.eat("SELF")
            if is_ref:
                ty = "&mut Self" if mut else "&Self"
            else:
                ty = "Self"
            return A.Param("self", ty, mutable=(ty in ("&mut Self", "Self")),
                           span=_span(start, tok))
        name_tok = self.expect("IDENT")
        if is_ref:
            self.error("references in parameters are written in the type, as `x: &i64`", start)
        self.expect(":")
        ty = self.parse_type()
        return A.Param(name_tok.text, ty, mutable=mut, span=_span(start))

    # -------------------------------------------------------------- struct
    def parse_struct(self, derives=None, allows=None, visibility="private"):
        start = self.expect("STRUCT")
        name = self.expect("IDENT").text
        tparams = self.parse_tparams()
        field_vis = {}
        if self.at("("):
            self.eat("(")
            tfields = []
            while not self.at(")"):
                fvis = self.parse_visibility()
                fname = str(len(tfields))
                if fvis != "private":
                    field_vis[fname] = fvis
                tfields.append((fname, self.parse_type()))
                if self.at(","):
                    self.eat(",")
                    continue
                break
            self.expect(")")
            if self.at(";"):
                self.eat(";")
            return A.StructDecl(name, tfields, span=_span(start), tparams=tparams,
                                derives=list(derives or []), allows=list(allows or []),
                                tuple=True, visibility=visibility, field_vis=field_vis)
        self.expect("{")
        fields = []
        while not self.at("}"):
            fvis = self.parse_visibility()
            fname = self.expect("IDENT").text
            self.expect(":")
            fty = self.parse_type()
            fields.append((fname, fty))
            if fvis != "private":
                field_vis[fname] = fvis
            if self.at(","):
                self.eat(",")
                continue
            break
        self.expect("}")
        return A.StructDecl(name, fields, span=_span(start), tparams=tparams,
                            derives=list(derives or []), allows=list(allows or []),
                            visibility=visibility, field_vis=field_vis)

    # ---------------------------------------------------------------- enum
    def parse_enum(self, derives=None, allows=None, visibility="private"):
        start = self.expect("ENUM")
        name = self.expect("IDENT").text
        tparams = self.parse_tparams()
        self.expect("{")
        variants = []
        while not self.at("}"):
            vname = self.expect("IDENT").text
            args = None
            if self.at("("):
                self.eat("(")
                args = [self.parse_type()]
                while self.at(","):
                    self.eat(",")
                    if self.at(")"):
                        break
                    args.append(self.parse_type())
                self.expect(")")
                args = args
            variants.append((vname, args))
            if self.at(","):
                self.eat(",")
                continue
            break
        self.expect("}")
        return A.EnumDecl(name, variants, span=_span(start), tparams=tparams,
                          derives=list(derives or []), allows=list(allows or []),
                          visibility=visibility)

    # ------------------------------------------------------------------ use
    def parse_use(self, allows=None, visibility="private"):
        start = self.expect("USE")
        allow_list = list(allows or [])

        def seg():
            if self.at("SELF"):
                return self.eat("SELF").text
            if self.at("CRATE"):
                return self.eat("CRATE").text
            return self.expect("IDENT").text

        def parse_tree(prefix):
            if self.at("{"):
                self.eat("{")
                out = []
                while not self.at("}"):
                    out.extend(parse_tree(prefix))
                    if self.at(","):
                        self.eat(",")
                        if self.at("}"):
                            break
                        continue
                    break
                self.expect("}")
                return out
            if self.at("*"):
                self.eat("*")
                return [(prefix + ["*"], None)]
            segments = list(prefix) + [seg()]
            while self.at("::"):
                self.eat("::")
                if self.at("{"):
                    return parse_tree(segments)
                if self.at("*"):
                    self.eat("*")
                    segments.append("*")
                    break
                segments.append(seg())
            alias = None
            if self.at("AS"):
                self.eat("AS")
                alias = seg()
            return [(segments, alias)]

        if self.at("::"):
            self.eat("::")
        entries = parse_tree([])
        semi = self.expect(";")
        span = _span(start, semi)
        return [A.UseDecl(path, span=span, alias=alias, allows=list(allow_list),
                          visibility=visibility)
                for path, alias in entries]

    # ---------------------------------------------------------------- trait
    def parse_trait(self, allows=None, visibility="private"):
        start = self.expect("TRAIT")
        name = self.expect("IDENT").text
        if self.at("<"):
            self.error("generic traits are not supported in this compiler", self.peek())
        supertraits = []
        if self.at(":"):
            self.eat(":")
            while True:
                b = self.expect("IDENT").text
                while self.at("::"):
                    self.eat("::")
                    b = b + "::" + self.expect("IDENT").text
                supertraits.append(b)
                if self.at("+"):
                    self.eat("+")
                    continue
                break
        self.expect("{")
        methods = []
        assoc = []
        while not self.at("}"):
            mvis = self.parse_visibility()
            if self.at("IDENT") and self.peek().text == "type":
                self.eat("IDENT")
                aname = self.expect("IDENT").text
                self.expect(";")
                assoc.append(aname)
                continue
            mstart = self.expect("FN")
            mname = self.expect("IDENT").text
            if self.at("<"):
                self.error("generic trait methods are not supported in this compiler", self.peek())
            self.expect("(")
            params = []
            if not self.at(")"):
                while True:
                    params.append(self.parse_param())
                    if self.at(","):
                        self.eat(",")
                        if self.at(")"):
                            break
                        continue
                    break
            self.expect(")")
            ret = "()"
            if self.at("->"):
                self.eat("->")
                ret = self.parse_type()
            body = None
            if self.at("{"):
                body = self.parse_block()
            else:
                self.expect(";")
            methods.append(A.FnDecl(mname, params, ret, body, span=_span(mstart), tparams=[],
                                    visibility=mvis))
        self.expect("}")
        return A.TraitDecl(name, methods, span=_span(start), allows=list(allows or []), assoc=assoc,
                           visibility=visibility, supertraits=supertraits)

    # ---------------------------------------------------------------- impl
    def parse_impl(self, allows=None):
        start = self.expect("IMPL")
        tparams = self.parse_tparams()
        first_tok = self.expect("IDENT")
        first = first_tok.text
        first_args = []
        if self.at("<"):
            self.eat("<")
            while not self.at(">"):
                if self.at("LIFETIME"):
                    self.eat("LIFETIME")
                else:
                    first_args.append(self.parse_type())
                if self.at(","):
                    self.eat(",")
                    continue
                break
            self.expect(">")
        if self.at("FOR"):
            self.eat("FOR")
            if first_args and first != "From":
                self.error("traits do not take type parameters in this compiler", first_tok)
            target_tok = self.expect("IDENT")
            target = target_tok.text
            target_args = []
            if self.at("<"):
                self.eat("<")
                while not self.at(">"):
                    if self.at("LIFETIME"):
                        self.eat("LIFETIME")
                    else:
                        target_args.append(self.parse_type())
                    if self.at(","):
                        self.eat(",")
                        continue
                    break
                self.expect(">")
            tparams = self.parse_where(tparams)
            self.expect("{")
            methods = []
            assoc = {}
            while not self.at("}"):
                if self.at("IDENT") and self.peek().text == "type":
                    self.eat("IDENT")
                    aname = self.expect("IDENT").text
                    self.expect("=")
                    aty = self.parse_type()
                    self.expect(";")
                    assoc[aname] = aty
                    continue
                mattrs = self.parse_attrs()
                mvis = self.parse_visibility()
                methods.append(self.parse_fn(allows=(allows or []) + mattrs["allows"],
                                             visibility=mvis))
            self.expect("}")
            return A.ImplBlock(target, methods, span=_span(start), tparams=tparams,
                               args=target_args, trait_name=first, allows=list(allows or []),
                               assoc=assoc, trait_args=first_args)
        self.expect("{")
        methods = []
        while not self.at("}"):
            mattrs = self.parse_attrs()
            mvis = self.parse_visibility()
            methods.append(self.parse_fn(allows=(allows or []) + mattrs["allows"],
                                         visibility=mvis))
        self.expect("}")
        return A.ImplBlock(first, methods, span=_span(start), tparams=tparams,
                           args=first_args, allows=list(allows or []))

    # --------------------------------------------------------------- blocks
    def parse_block(self):
        open_tok = self.expect("{")
        stmts = []
        tail = None
        while not self.at("}"):
            t = self.peek()
            if t.kind == ";":
                self.eat(";")
                continue
            if t.kind == "LET":
                stmts.append(self.parse_let())
                continue
            if t.kind == "BREAK":
                self.eat("BREAK")
                self.expect(";")
                stmts.append(A.Break(span=_span(t)))
                continue
            if t.kind == "CONTINUE":
                self.eat("CONTINUE")
                self.expect(";")
                stmts.append(A.Continue(span=_span(t)))
                continue
            if t.kind == "WHILE":
                stmts.append(self.parse_while())
                continue
            if t.kind == "LOOP":
                stmts.append(self.parse_loop())
                continue
            if t.kind == "FOR":
                stmts.append(self.parse_for())
                continue
            if t.kind == "UNSAFE":
                self.eat("UNSAFE")
                body = self.parse_block()
                stmts.append(A.UnsafeStmt(body, span=_span(t)))
                continue
            if t.kind in ("FN", "STRUCT", "ENUM", "IMPL"):
                self.error("nested items are not supported; define them at the top level", t)
            # expression statement or tail expression
            e = self.parse_expr()
            if self.at(";"):
                self.eat(";")
                stmts.append(A.ExprStmt(e, span=_span(t)))
            elif self.at("}"):
                tail = e
                break
            elif isinstance(e, (A.IfExpr, A.IfLetExpr, A.MatchExpr, A.BlockExpr)):
                stmts.append(A.ExprStmt(e, span=_span(t)))
            else:
                self.error("expected `;`", self.peek())
        close = self.expect("}")
        return A.Block(stmts, tail, span=_span(open_tok, close))

    def parse_let(self):
        start = self.expect("LET")
        if self.at("("):
            pat = self.parse_let_tuple(start)
            ty = None
            if self.at(":"):
                self.eat(":")
                ty = self.parse_type()
            if not self.at("="):
                self.error("`let` without an initializer is not supported")
            self.eat("=")
            value = self.parse_expr()
            self.expect(";")
            return A.Let(None, ty, value, False, span=_span(start), pat=pat)
        mutable = False
        if self.at("MUT"):
            self.eat("MUT")
            mutable = True
        name = self.expect("IDENT").text
        ty = None
        if self.at(":"):
            self.eat(":")
            ty = self.parse_type()
        if not self.at("="):
            self.error("`let` without an initializer is not supported (also: in Rust you'd need a type and a later assignment; we only do the easy one)")
        self.eat("=")
        value = self.parse_expr()
        self.expect(";")
        return A.Let(name, ty, value, mutable, span=_span(start))

    def parse_let_tuple(self, start):
        self.expect("(")
        items = []
        while not self.at(")"):
            m = False
            if self.at("MUT"):
                self.eat("MUT")
                m = True
            t = self.expect("IDENT")
            if self.at("("):
                self.error("nested tuple patterns in `let` are not supported in this compiler", self.peek())
            items.append(A.LetPat(name=t.text, mutable=m, span=_span(t)))
            if self.at(","):
                self.eat(",")
                continue
            break
        self.expect(")")
        return A.LetPat(items=items, span=_span(start))

    def parse_return(self):
        start = self.expect("RETURN")
        if self.at(";"):
            self.eat(";")
            return A.Return(None, span=_span(start))
        e = self.parse_expr()
        self.expect(";")
        return A.Return(e, span=_span(start))

    def parse_while(self):
        start = self.expect("WHILE")
        if self.at("LET"):
            self.eat("LET")
            pat = self.parse_pattern()
            self.expect("=")
            val = self.parse_expr(allow_struct=False)
            body = self.parse_block()
            return A.WhileLet(pat, val, body, span=_span(start))
        cond = self.parse_expr(allow_struct=False)
        body = self.parse_block()
        return A.While(cond, body, span=_span(start))

    def parse_loop(self):
        start = self.expect("LOOP")
        body = self.parse_block()
        return A.Loop(body, span=_span(start))

    def parse_for(self):
        start = self.expect("FOR")
        if self.at("("):
            pat = self.parse_pat_single()
            if not isinstance(pat, (A.PatTuple, A.PatIdent, A.PatWild)):
                self.error("this `for` pattern is not supported in this compiler (use `x`, `_` or `(a, b)`)", start)
            var = None
        else:
            var_tok = self.expect("IDENT")
            var = var_tok.text
            pat = A.PatWild(span=_span(var_tok)) if var == "_" else A.PatIdent(var, span=_span(var_tok))
        self.expect("IN")
        it = self.parse_expr(allow_struct=False)
        body = self.parse_block()
        if var is not None and isinstance(pat, A.PatIdent):
            return A.For(var, it, body, span=_span(start))
        return A.For(None, it, body, span=_span(start), pat=pat)

    # ------------------------------------------------------------ expressions
    def parse_expr(self, allow_struct=True):
        return self.parse_assign(allow_struct)

    COMPOUND_OPS = {"+=": "+", "-=": "-", "*=": "*", "/=": "/", "%=": "%",
                    "&=": "&", "|=": "|", "^=": "^", "<<=": "<<"}

    def _adjacent(self, k=0):
        """True if token i+k and token i+k+1 touch with no gap (for `>>` / `>>=`)."""
        a, b = self.peek(k), self.peek(k + 1)
        return (a.file == b.file and a.end_line == b.line and a.end_col == b.col)

    def parse_assign(self, allow_struct):
        left = self.parse_range(allow_struct)
        if self.peek().kind in self.COMPOUND_OPS:
            op = self.COMPOUND_OPS[self.eat().kind]
            right = self.parse_assign(allow_struct)
            return A.Assign(left, right, span=left.span, op=op)
        if self.at(">") and self.peek(1).kind == ">=" and self._adjacent():
            self.eat(">")
            self.eat(">=")
            right = self.parse_assign(allow_struct)
            return A.Assign(left, right, span=left.span, op=">>")
        if self.at("="):
            self.eat("=")
            right = self.parse_assign(allow_struct)
            return A.Assign(left, right, span=left.span)
        return left

    RANGE_TERMS = (",", ")", "]", "}", ";", "{", "EOF")

    def parse_range(self, allow_struct):
        if self.at("..") or self.at("..="):
            start_tok = self.peek()
            incl = self.at("..=")
            self.eat("..=" if incl else "..")
            if self.peek().kind in self.RANGE_TERMS:
                if incl:
                    self.error("`..=` needs an end (e.g. `..=n`)", start_tok)
                return A.Range(None, None, False, span=_span(start_tok))
            right = self.parse_or(allow_struct)
            sp = A.Span(start_tok.line, start_tok.col,
                        right.span.end_line, right.span.end_col, start_tok.file)
            return A.Range(None, right, incl, span=sp)
        left = self.parse_or(allow_struct)
        if self.at("..") or self.at("..="):
            incl = self.at("..=")
            op = self.eat()
            if self.peek().kind in self.RANGE_TERMS:
                if incl:
                    self.error("`..=` needs an end (e.g. `a..=b`)", op)
                sp = A.Span(left.span.line, left.span.col,
                            op.end_line, op.end_col, left.span.file)
                return A.Range(left, None, False, span=sp)
            right = self.parse_or(allow_struct)
            sp = A.Span(left.span.line, left.span.col,
                        right.span.end_line, right.span.end_col, left.span.file)
            return A.Range(left, right, incl, span=sp)
        return left

    def parse_or(self, allow_struct):
        e = self.parse_and(allow_struct)
        while self.at("||"):
            self.eat("||")
            r = self.parse_and(allow_struct)
            e = A.Binary("||", e, r, span=e.span)
        return e

    def parse_and(self, allow_struct):
        e = self.parse_cmp(allow_struct)
        while self.at("&&"):
            self.eat("&&")
            r = self.parse_cmp(allow_struct)
            e = A.Binary("&&", e, r, span=e.span)
        return e

    def parse_cmp(self, allow_struct):
        e = self.parse_bitor(allow_struct)
        if self.peek().kind in ("==", "!=", "<", ">", "<=", ">="):
            op = self.eat().kind
            r = self.parse_bitor(allow_struct)
            e = A.Binary(op, e, r, span=e.span)
        return e

    def parse_bitor(self, allow_struct):
        e = self.parse_bitxor(allow_struct)
        while self.at("|"):
            self.eat("|")
            r = self.parse_bitxor(allow_struct)
            e = A.Binary("|", e, r, span=e.span)
        return e

    def parse_bitxor(self, allow_struct):
        e = self.parse_bitand(allow_struct)
        while self.at("^"):
            self.eat("^")
            r = self.parse_bitand(allow_struct)
            e = A.Binary("^", e, r, span=e.span)
        return e

    def parse_bitand(self, allow_struct):
        e = self.parse_shift(allow_struct)
        while self.at("&") and not self.at("&&"):
            self.eat("&")
            r = self.parse_shift(allow_struct)
            e = A.Binary("&", e, r, span=e.span)
        return e

    def parse_shift(self, allow_struct):
        e = self.parse_add(allow_struct)
        while True:
            if self.at("<<"):
                self.eat("<<")
                r = self.parse_add(allow_struct)
                e = A.Binary("<<", e, r, span=e.span)
            elif self.at(">") and self.peek(1).kind == ">" and self._adjacent():
                self.eat(">")
                self.eat(">")
                r = self.parse_add(allow_struct)
                e = A.Binary(">>", e, r, span=e.span)
            else:
                return e

    def parse_add(self, allow_struct):
        e = self.parse_mul(allow_struct)
        while self.peek().kind in ("+", "-"):
            op = self.eat().kind
            r = self.parse_mul(allow_struct)
            e = A.Binary(op, e, r, span=e.span)
        return e

    def parse_mul(self, allow_struct):
        e = self.parse_cast(allow_struct)
        while self.peek().kind in ("*", "/", "%"):
            op = self.eat().kind
            r = self.parse_cast(allow_struct)
            e = A.Binary(op, e, r, span=e.span)
        return e

    def parse_cast(self, allow_struct):
        e = self.parse_unary(allow_struct)
        while self.at("AS"):
            tok = self.eat("AS")
            ty = self.parse_type()
            e = A.Cast(e, ty, span=_span(tok))
        return e

    def parse_unary(self, allow_struct):
        t = self.peek()
        if t.kind == "-":
            self.eat("-")
            nxt = self.peek()
            if nxt.kind == "INT" and nxt.value == 1 << 63:
                suf = _num_suffix(nxt.text)
                if not suf or suf == "i64":
                    self.eat("INT")
                    return A.IntLit(-(1 << 63), span=_span(t), suffix=suf)
            return A.Unary("-", self.parse_unary(allow_struct), span=_span(t))
        if t.kind == "!":
            self.eat("!")
            return A.Unary("!", self.parse_unary(allow_struct), span=_span(t))
        if t.kind == "*":
            self.eat("*")
            return A.Unary("*", self.parse_unary(allow_struct), span=_span(t))
        if t.kind == "&":
            self.eat("&")
            if self.at("MUT"):
                self.eat("MUT")
                return A.Unary("&mut", self.parse_unary(allow_struct), span=_span(t))
            return A.Unary("&", self.parse_unary(allow_struct), span=_span(t))
        if t.kind in ("|", "||"):
            return self.parse_closure()
        if t.kind == "IDENT" and t.text == "move" and self.peek(1).kind in ("|", "||"):
            self.eat("IDENT")
            return self.parse_closure(move=True)
        if t.kind == "BREAK":
            self.eat("BREAK")
            return A.Break(span=_span(t))
        if t.kind == "CONTINUE":
            self.eat("CONTINUE")
            return A.Continue(span=_span(t))
        if t.kind == "RETURN":
            self.eat("RETURN")
            if self.peek().kind in (",", "}", ")", ";", "]"):
                return A.Return(None, span=_span(t))
            return A.Return(self.parse_expr(allow_struct), span=_span(t))
        return self.parse_postfix(allow_struct)

    def parse_closure(self, move=False):
        start = self.peek()
        params = []
        if self.at("||"):
            self.eat("||")
        else:
            self.expect("|")
            if not self.at("|"):
                while True:
                    params.append(self.parse_closure_param())
                    if self.at(","):
                        self.eat(",")
                        if self.at("|"):
                            break
                        continue
                    break
            self.expect("|")
        body = self.parse_expr()
        return A.Closure(params, body, span=_span(start), move=move)

    def parse_closure_param(self):
        t = self.peek()
        if t.kind in ("(", "&"):
            pat = self.parse_pat_single()
            ty = None
            if self.at(":"):
                self.eat(":")
                ty = self.parse_type()
            return A.ClosureParam(ty=ty, pat=pat, span=_span(t))
        if t.kind == "MUT":
            self.eat("MUT")
            name_tok = self.expect("IDENT")
            ty = None
            if self.at(":"):
                self.eat(":")
                ty = self.parse_type()
            return A.ClosureParam(name=name_tok.text, ty=ty, span=_span(t))
        name_tok = self.expect("IDENT")
        ty = None
        if self.at(":"):
            self.eat(":")
            ty = self.parse_type()
        if name_tok.text == "_":
            return A.ClosureParam(ty=ty, pat=A.PatWild(span=_span(name_tok)), span=_span(name_tok))
        return A.ClosureParam(name=name_tok.text, ty=ty, span=_span(name_tok))

    def parse_postfix(self, allow_struct):
        e = self.parse_primary(allow_struct)
        while True:
            t = self.peek()
            if t.kind == "(":
                args = self.parse_args()
                e = A.Call(e, args, span=e.span)
            elif t.kind == ".":
                self.eat(".")
                if self.at("INT"):
                    nt = self.eat("INT")
                    name_tok = Token("IDENT", str(nt.value), str(nt.value),
                                     nt.line, nt.col, nt.end_line, nt.end_col,
                                     nt.file)
                else:
                    name_tok = self.expect("IDENT")
                targs = None
                if self.at("::") and self.peek(1).kind == "<":
                    self.eat("::")
                    self.eat("<")
                    targs = [self.parse_type()]
                    while self.at(","):
                        self.eat(",")
                        if self.at(">"):
                            break
                        targs.append(self.parse_type())
                    self.expect(">")
                if self.at("("):
                    args = self.parse_args()
                    e = A.MethodCall(e, name_tok.text, args, span=e.span, turbofish=targs)
                else:
                    e = A.Field(e, name_tok.text, span=e.span)
            elif t.kind == "[":
                self.eat("[")
                self.in_index += 1
                try:
                    idx = self.parse_expr()
                finally:
                    self.in_index -= 1
                self.expect("]")
                e = A.Index(e, idx, span=e.span)
            elif t.kind == "?":
                self.eat("?")
                e = A.TryExpr(e, span=e.span)
            else:
                break
        return e

    def parse_args(self):
        self.expect("(")
        args = []
        if not self.at(")"):
            args.append(self.parse_expr())
            while self.at(","):
                self.eat(",")
                if self.at(")"):
                    break
                args.append(self.parse_expr())
        self.expect(")")
        return args

    def parse_primary(self, allow_struct):
        t = self.peek()
        if t.kind == "INT":
            self.eat()
            return A.IntLit(t.value, span=_span(t), suffix=_num_suffix(t.text))
        if t.kind == "FLOAT":
            self.eat()
            return A.FloatLit(t.value, span=_span(t), suffix=_num_suffix(t.text))
        if t.kind == "STR":
            self.eat()
            return A.StrLit(t.value, span=_span(t))
        if t.kind == "CHAR":
            self.eat()
            return A.CharLit(t.value, span=_span(t))
        if t.kind in ("TRUE", "FALSE"):
            self.eat()
            return A.BoolLit(t.kind == "TRUE", span=_span(t))
        if t.kind == "[":
            self.eat("[")
            if self.at("]"):
                close = self.eat("]")
                return A.ArrayLit([], False, span=_span(t, close))
            first = self.parse_expr()
            if self.at(";"):
                self.eat(";")
                n = self.parse_expr()
                close = self.expect("]")
                return A.ArrayLit([first, n], True, span=_span(t, close))
            items = [first]
            while self.at(","):
                self.eat(",")
                if self.at("]"):
                    break
                items.append(self.parse_expr())
            close = self.expect("]")
            return A.ArrayLit(items, False, span=_span(t, close))
        if t.kind == "(":
            self.eat("(")
            if self.at(")"):
                close = self.eat(")")
                return A.TupleLit([], span=_span(t, close))
            first = self.parse_expr()
            if self.at(","):
                items = [first]
                while self.at(","):
                    self.eat(",")
                    if self.at(")"):
                        break
                    items.append(self.parse_expr())
                close = self.expect(")")
                return A.TupleLit(items, span=_span(t, close))
            self.expect(")")
            return first
        if t.kind == "{":
            open_tok = t
            b = self.parse_block()
            return A.BlockExpr(b, span=_span(open_tok))
        if t.kind == "IF":
            return self.parse_if()
        if t.kind == "MATCH":
            return self.parse_match()
        if t.kind == "SELF":
            self.eat()
            parts = ["self"]
            while self.at("::"):
                self.eat("::")
                parts.append(self.expect("IDENT").text)
            if len(parts) == 1:
                return A.Ident("self", span=_span(t))
            return A.Path(parts, span=_span(t))
        if t.kind == "IDENT":
            self.eat()
            name = t.text
            if self.at("!"):
                return self.parse_macro(name, t)
            parts = [name]
            while self.at("::"):
                self.eat("::")
                parts.append(self.expect("IDENT").text)
            if len(parts) == 1 and self.at("{") and allow_struct:
                return self.parse_struct_lit(name, t)
            if len(parts) > 1 and self.at("{") and allow_struct:
                return self.parse_struct_lit("::".join(parts), t)
            if len(parts) == 1:
                return A.Ident(name, span=_span(t))
            return A.Path(parts, span=_span(t))
        self.error(f"expected expression, found `{_show(t)}`", t)

    def parse_struct_lit(self, name, start):
        self.expect("{")
        fields = []
        while not self.at("}"):
            fname_tok = self.expect("IDENT")
            fname = fname_tok.text
            if self.at(":"):
                self.eat(":")
                val = self.parse_expr()
            else:
                # field shorthand: Point { x, y }
                val = A.Ident(fname, span=_span(fname_tok))
            fields.append((fname, val))
            if self.at(","):
                self.eat(",")
                continue
            break
        self.expect("}")
        return A.StructLit(name, fields, span=_span(start))

    def parse_else(self):
        if not self.at("ELSE"):
            return None
        self.eat("ELSE")
        if self.at("IF"):
            inner = self.parse_if()
            return A.Block([], inner, span=inner.span)
        return self.parse_block()

    def parse_if(self):
        start = self.expect("IF")
        if self.at("LET"):
            self.eat("LET")
            pat = self.parse_pattern()
            self.expect("=")
            val = self.parse_expr(allow_struct=False)
            then = self.parse_block()
            els = self.parse_else()
            return A.IfLetExpr(pat, val, then, els, span=_span(start))
        cond = self.parse_expr(allow_struct=False)
        then = self.parse_block()
        els = self.parse_else()
        return A.IfExpr(cond, then, els, span=_span(start))

    def parse_match(self):
        start = self.expect("MATCH")
        scrut = self.parse_expr(allow_struct=False)
        self.expect("{")
        arms = []
        while not self.at("}"):
            pat = self.parse_pattern()
            guard = None
            if self.at("IF"):
                self.eat("IF")
                guard = self.parse_expr()
            self.expect("=>")
            if self.at("{"):
                body = self.parse_block()
            else:
                e = self.parse_expr()
                body = A.Block([], e, span=e.span)
            arms.append(A.Arm(pat, body, span=pat.span, guard=guard))
            if self.at(","):
                self.eat(",")
        self.expect("}")
        return A.MatchExpr(scrut, arms, span=_span(start))

    def parse_pattern(self):
        start = self.peek()
        alts = [self.parse_pat_single()]
        while self.at("|"):
            self.eat("|")
            alts.append(self.parse_pat_single())
        if len(alts) == 1:
            return alts[0]
        return A.PatOr(alts, span=_span(start))

    def parse_pat_single(self):
        t = self.peek()
        if t.kind == "(":
            self.eat("(")
            if self.at(")"):
                close = self.eat(")")
                return A.PatTuple([], span=_span(t, close))
            first = self.parse_pattern()
            if self.at(","):
                items = [first]
                while self.at(","):
                    self.eat(",")
                    if self.at(")"):
                        break
                    items.append(self.parse_pattern())
                close = self.expect(")")
                return A.PatTuple(items, span=_span(t, close))
            close = self.expect(")")
            return first       # `(pat)`: grouping only; a 1-tuple needs `(pat,)`
        if t.kind == "&":
            self.eat("&")
            mut = False
            if self.at("MUT"):
                self.eat("MUT")
                mut = True
            return A.PatRef(self.parse_pat_single(), mutable=mut, span=_span(t))
        if t.kind == "MUT":
            self.eat("MUT")
            name_tok = self.expect("IDENT")
            return A.PatIdent(name_tok.text, span=_span(t, name_tok), is_ref=False, is_mut=True)
        if t.kind == "IDENT":
            if t.text == "ref" and (
                self.peek(1).kind == "MUT"
                or self.peek(1).kind == "IDENT"
            ):
                self.eat("IDENT")
                is_mut = False
                if self.at("MUT"):
                    self.eat("MUT")
                    is_mut = True
                name_tok = self.expect("IDENT")
                subpat = None
                if self.at("@"):
                    self.eat("@")
                    subpat = self.parse_pat_single()
                return A.PatIdent(
                    name_tok.text,
                    span=_span(t, subpat.span if subpat is not None else name_tok),
                    is_ref=True,
                    is_mut=is_mut,
                    subpat=subpat,
                )
            if t.text == "_":
                self.eat()
                return A.PatWild(span=_span(t))
            if self.peek(1).kind == "@":
                self.eat()
                self.eat("@")
                sub = self.parse_pat_single()
                return A.PatAt(t.text, sub, span=_span(t))
            if t.text == "None":
                self.eat()
                return A.PatPath(["None"], [], span=_span(t))
            name = t.text
            if self.peek(1).kind == "::":
                self.eat()
                parts = [name]
                while self.at("::"):
                    self.eat("::")
                    parts.append(self.expect("IDENT").text)
                sub = self.parse_pat_sub() if self.at("(") else []
                return A.PatPath(parts, sub, span=_span(t))
            if self.peek(1).kind == "(":
                self.eat()
                sub = self.parse_pat_sub()
                return A.PatPath([name], sub, span=_span(t))
            self.eat()
            return A.PatIdent(name, span=_span(t))
        if t.kind == "INT":
            self.eat()
            return A.PatLit("int", t.value, span=_span(t))
        if t.kind == "STR":
            self.eat()
            return A.PatLit("str", t.value, span=_span(t))
        if t.kind == "CHAR":
            self.eat()
            return A.PatLit("char", t.value, span=_span(t))
        if t.kind in ("TRUE", "FALSE"):
            self.eat()
            return A.PatLit("bool", t.kind == "TRUE", span=_span(t))
        if t.kind == "-" and self.peek(1).kind == "INT":
            self.eat("-")
            v = self.eat("INT")
            return A.PatLit("int", -v.value, span=_span(t))
        self.error(f"expected pattern, found `{_show(t)}`", t)

    def parse_pat_sub(self):
        self.expect("(")
        subs = []
        if not self.at(")"):
            subs.append(self.parse_pattern())
            while self.at(","):
                self.eat(",")
                if self.at(")"):
                    break
                subs.append(self.parse_pattern())
        self.expect(")")
        return subs

    # --------------------------------------------------------------- macros
    def parse_macro(self, name, start):
        self.expect("!")
        if name == "vec":
            if self.at("("):
                open_k, close_k = "(", ")"
            elif self.at("["):
                open_k, close_k = "[", "]"
            else:
                self.error("expected `[` or `(` after `vec!`")
            self.eat(open_k)
            if self.at(close_k):
                self.eat(close_k)
                return A.Macro("vec", None, [], False, span=_span(start))
            first = self.parse_expr()
            if self.at(";"):
                self.eat(";")
                n = self.parse_expr()
                self.expect(close_k)
                return A.Macro("vec", None, [first, n], True, span=_span(start))
            items = [first]
            while self.at(","):
                self.eat(",")
                if self.at(close_k):
                    break
                items.append(self.parse_expr())
            self.expect(close_k)
            return A.Macro("vec", None, items, False, span=_span(start))

        if name == "matches":
            self.expect("(")
            if self.at(")"):
                self.eat(")")
                raise CompileError(
                    "this macro takes 2 arguments but 0 were supplied",
                    code="E0061", span=_span(start),
                    labels=[Label(_span(start), "expected 2 arguments, found 0", True)])
            val = self.parse_expr()
            if not self.at(","):
                if self.at(")"):
                    self.eat(")")
                    raise CompileError(
                        "this macro takes 2 arguments but 1 was supplied",
                        code="E0061", span=_span(start),
                        labels=[Label(_span(start), "expected 2 arguments, found 1", True)])
                self.error("expected `,`")
            self.eat(",")
            pat = self.parse_pattern()
            close = self.expect(")")
            return A.Macro("matches", None, [val, pat], False, span=_span(start))

        if name == "try":
            if not self.at("("):
                self.error("expected `(` after `try!`")
            self.eat("(")
            if self.at(")"):
                self.eat(")")
                raise CompileError(
                    "this macro takes 1 argument but 0 were supplied",
                    code="E0061", span=_span(start),
                    labels=[Label(_span(start), "expected 1 argument, found 0", True)])
            expr = self.parse_expr()
            if self.at(","):
                self.eat(",")
                if not self.at(")"):
                    raise CompileError(
                        "this macro takes 1 argument",
                        code="E0061", span=_span(start),
                        labels=[Label(_span(start), "unexpected extra argument to `try!`", True)])
            close = self.expect(")")
            return A.TryExpr(expr, span=_span(start, close))

        if name in ("write", "writeln"):
            if not self.at("("):
                self.error(f"expected `(` after `{name}!`")
            self.eat("(")
            newline = name == "writeln"
            need = 1 if newline else 2
            if self.at(")"):
                self.eat(")")
                raise CompileError(
                    f"this macro takes at least {need} argument{'s' if need != 1 else ''} "
                    f"but 0 were supplied",
                    code="E0061", span=_span(start),
                    labels=[Label(_span(start),
                                  f"expected at least {need} argument{'s' if need != 1 else ''}, found 0", True)])
            target = self.parse_expr()
            if self.at(")"):
                close = self.eat(")")
                if not newline:
                    raise CompileError(
                        "this macro takes at least 2 arguments but 1 was supplied",
                        code="E0061", span=_span(start),
                        labels=[Label(_span(start), "expected at least 2 arguments, found 1", True)])
                return A.WriteMacro(target, None, [], True, span=_span(start, close))
            self.expect(",")
            if self.at(")"):
                close = self.eat(")")
                if not newline:
                    raise CompileError(
                        "this macro takes at least 2 arguments but 1 was supplied",
                        code="E0061", span=_span(start),
                        labels=[Label(_span(start), "expected at least 2 arguments, found 1", True)])
                return A.WriteMacro(target, None, [], True, span=_span(start, close))
            if not self.at("STR"):
                self.error("the format string must be a string literal (no runtime format strings)")
            fmt = self.eat("STR").value
            args = []
            while self.at(","):
                self.eat(",")
                if self.at(")"):
                    break
                args.append(self.parse_expr())
            close = self.expect(")")
            return A.WriteMacro(target, fmt, args, newline, span=_span(start, close))

        if name not in ("println", "print", "eprintln", "eprint", "format", "panic",
                        "unreachable", "assert", "assert_eq", "assert_ne"):
            raise CompileError(f"cannot find macro `{name}!` in this scope",
                               span=_span(start))
        if not self.at("("):
            self.error(f"expected `(` after `{name}!`")
        self.eat("(")
        if name in ("assert", "assert_eq", "assert_ne"):
            need = 1 if name == "assert" else 2
            exps = []
            if not self.at(")"):
                exps.append(self.parse_expr())
                while self.at(","):
                    self.eat(",")
                    if self.at(")"):
                        break
                    exps.append(self.parse_expr())
            self.expect(")")
            if len(exps) < need:
                got = len(exps)
                raise CompileError(
                    f"this macro takes at least {need} argument{'s' if need != 1 else ''} "
                    f"but {got} {'were' if got != 1 else 'was'} supplied",
                    code="E0061", span=_span(start),
                    labels=[Label(_span(start), f"expected at least {need} argument{'s' if need != 1 else ''}, found {got}", True)])
            fmt = None
            rest = exps[need:]
            if rest:
                msg_expr = rest[0]
                if not isinstance(msg_expr, A.StrLit):
                    raise CompileError(
                        "format argument must be a string literal",
                        span=getattr(msg_expr, "span", _span(start)))
                fmt = msg_expr.value
                rest = rest[1:]
            return A.Macro(name, fmt, exps[:need] + rest, False, span=_span(start))
        if self.at(")"):
            self.eat(")")
            return A.Macro(name, None, [], False, span=_span(start))
        if name == "unreachable":
            # unreachable!("msg") -- treat the string like panic!
            fmt = None
            if self.at("STR"):
                fmt = self.eat().value
            self.expect(")")
            return A.Macro("unreachable", fmt, [], False, span=_span(start))
        if not self.at("STR"):
            self.error("the format string must be a string literal (no runtime format strings)")
        fmt = self.eat().value
        args = []
        while self.at(","):
            self.eat(",")
            if self.at(")"):
                break
            args.append(self.parse_expr())
        self.expect(")")
        return A.Macro(name, fmt, args, False, span=_span(start))


def _show(t: Token):
    if t.kind == "EOF":
        return "EOF"
    return t.text or t.kind
