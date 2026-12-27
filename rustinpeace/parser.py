"""Hand-written recursive-descent parser for the rustinpeace Rust subset.

Yes, a hand-written recursive descent parser -- because that is how the real
ones (rustc, ruff, rustpython) do it, and because it gives us nice spans for
the diagnostics.
"""
from . import ast_nodes as A
from .builtin_traits import DERIVABLE
from .configuration import BuildConfig
from .diagnostics import CompileError, Label
from .lexer import Token
from .types import compact_tuple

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
            if suf.startswith("f") and text.startswith("0x"):
                return ""
            return suf
    return ""


def _span(a, b=None):
    b = b or a
    return A.Span(a.line, a.col, b.end_line, b.end_col, getattr(a, "file", ""))


class Parser:
    def __init__(self, tokens, *, config=None, source_index=0, read_asset=None):
        self.config = config
        self.read_asset = read_asset
        self.source_index = source_index
        self._lengths = {}
        self.toks = tokens
        self.i = 0
        self.in_index = 0
        self._postfix_base = None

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
        # With no space in `let x: Option<T>=...` the lexer produced >=.
        # Only split it in contexts that explicitly expect a closing angle.
        if kind == ">" and self.at(">="):
            t = self.peek()
            self.toks[self.i] = Token("=", "=", None, t.line, t.col + 1, t.end_line, t.end_col, t.file)
            return Token(">", ">", None, t.line, t.col, t.line, t.col + 1, t.file)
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
            if self.config is not None and not self.config.enabled(attrs["attrs"]):
                self._skip_inactive_item()
                continue
            t = self.peek()
            paths = [a for a in attrs["attrs"] if a.name == "path"]
            if paths and t.kind != "MOD":
                self.error("the `path` attribute applies to modules", t)
            if len(paths) > 1:
                raise CompileError("multiple `path` attributes", span=paths[1].span)
            item_start = len(items)
            token_start = self.i
            parent_lengths, self._lengths = self._lengths, {}
            if t.kind == "FN":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.append(self.parse_fn(allows=allows, visibility=vis))
            elif t.kind == "IDENT" and t.text == "type":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                self.eat("IDENT")
                name = self.expect("IDENT").text
                begin = self.i
                params = self.parse_tparams()
                lifetimes, _ = self._lifetime_params(begin)
                lifetime_order = self._lifetime_arguments(begin)
                self.expect("=")
                start = self.i
                ty = self.parse_type()
                alias = A.TypeAlias(name, ty, t.span, params, list(allows), vis)
                alias.lifetime_params = lifetimes
                alias.lifetime_order = lifetime_order
                alias.lifetime_args = self._lifetime_arguments(start)
                alias.field_regions = [(self.toks[i+1].text if self.toks[i+1].kind == "LIFETIME"
                                        else "", self.toks[i].span)
                                       for i in range(start, self.i) if self.toks[i].kind == "&"]
                self.expect(";")
                items.append(alias)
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
                module = self.parse_mod(allows=allows, visibility=vis)
                if paths:
                    module.source_path = paths[0].value
                items.append(module)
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
                    f"expected item (fn, struct, enum, type, impl, trait, const, static, use, mod, extern crate), found `{_show(t)}`", t)
            lengths, self._lengths = self._lengths, parent_lengths
            for item in items[item_start:]:
                if lengths:
                    item.array_lengths = lengths
                if isinstance(item, (A.StructDecl, A.EnumDecl)):
                    item.lifetime_params = set()
                    item.field_regions = []
                    for i in range(token_start + 2, self.i):
                        tok, nxt = self.toks[i], self.toks[i + 1]
                        if tok.kind == "LIFETIME" and self.toks[i - 1].kind in ("<", ","):
                            item.lifetime_params.add(tok.text)
                        if tok.kind == "&" and self.toks[i - 1].kind in (":", "(", ",", "<", "[", "&", "MUT", "LIFETIME", "PUB"):
                            item.field_regions.append((nxt.text if nxt.kind == "LIFETIME" else "", tok.span))
                if isinstance(item, A.FnDecl):
                    item.attrs = attrs["attrs"]
                elif any(a.name == "test" for a in attrs["attrs"]):
                    self.error("the `#[test]` attribute may only be used on a free function", t)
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

    def _skip_inactive_item(self):
        """Skip a disabled item's balanced token trees before loading its modules."""
        pairs = {"(": ")", "[": "]", "{": "}"}
        stack = []
        head = self.peek()
        ends_at_brace = head.kind not in ("USE", "STATIC", "CONST") or (
            head.kind == "CONST" and self.peek(1).kind == "FN")
        while not self.at("EOF"):
            tok = self.eat()
            if tok.kind in pairs:
                stack.append(pairs[tok.kind])
            elif tok.kind in (")", "]", "}"):
                if not stack or stack.pop() != tok.kind:
                    self.error("mismatched delimiter in disabled item", tok)
                if not stack and tok.kind == "}" and ends_at_brace:
                    if self.at(";"):
                        self.eat(";")
                    return
            elif tok.kind == ";" and not stack:
                return
        self.error("unterminated item after configuration attribute", head)

    def _cfg_predicate(self):
        start = self.peek()
        if start.kind not in ("IDENT", "TRUE", "FALSE"):
            self.error("expected a configuration predicate", start)
        name = self.eat().text
        value, args = None, []
        if self.at("="):
            self.eat("=")
            value = self.expect("STR").value
        elif self.at("("):
            self.eat("(")
            while not self.at(")"):
                args.append(self._cfg_predicate())
                if not self.at(","):
                    break
                self.eat(",")
            self.expect(")")
        return A.Attr(name, args, value, span=_span(start))

    HINT_ATTRS = frozenset(("inline", "cold", "must_use", "doc", "cfg", "test", "ignore", "should_panic", "default"))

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
                if attr == "path" and tok.kind != "STR":
                    self.error("expected a string literal for the module path", tok)
                if tok.kind in ("STR", "INT", "FLOAT", "CHAR", "IDENT"):
                    value = self.eat(tok.kind).value if tok.kind != "IDENT" else self.eat("IDENT").text
                else:
                    self.error("expected literal value after `=` in attribute")
            elif self.at("("):
                self.eat("(")
                while not self.at(")"):
                    if attr in ("cfg", "cfg_attr"):
                        args.append(self._cfg_predicate())
                    elif attr == "should_panic":
                        key = self.expect("IDENT")
                        if key.text != "expected" or value is not None:
                            self.error("expected `expected = \"message\"` in should_panic", key)
                        self.expect("=")
                        value = self.expect("STR").value
                    else:
                        args.append(self.expect("IDENT").text)
                    if not self.at(","):
                        break
                    self.eat(",")
                self.expect(")")
            self.expect("]")
            if attr == "cfg_attr":
                if len(args) < 2:
                    self.error("cfg_attr expects a predicate and an attribute", start)
                if (self.config or BuildConfig()).matches(args[0]):
                    for enabled in args[1:]:
                        if enabled.name in ("derive", "allow"):
                            enabled.args = [arg.name for arg in enabled.args]
                        elif enabled.name == "should_panic" and enabled.args:
                            enabled.value = enabled.args[0].value
                        raw.append(enabled)
            else:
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
                    if nm not in DERIVABLE:
                        raise CompileError(
                            f"cannot find derive macro `{nm}` in this scope", code="E0425", span=a.span,
                            note="supported derives include " + ", ".join(sorted(DERIVABLE)))
                    if nm in derives:
                        raise CompileError(f"conflicting implementations of trait `{nm}`",
                                           code="E0119", span=a.span)
                    derives.append(nm)
            elif a.name == "allow":
                if not a.args and a.value is None:
                    raise CompileError(
                        f"attribute `{a.name}` needs arguments, e.g. `#[{a.name}(...)]`",
                        span=a.span)
                for nm in a.args:
                    if nm not in allows:
                        allows.append(nm)
            elif a.name == "path":
                if not isinstance(a.value, str) or "\x00" in a.value or not a.value:
                    raise CompileError("expected a nonempty string literal for the module path", span=a.span)
            elif a.name in self.HINT_ATTRS:
                continue
            else:
                raise CompileError(
                    f"cannot find attribute `{a.name}` in this scope", span=a.span,
                    note="supported attributes include `#[derive(...)]`, `#[allow(...)]`, `#[cfg(...)]` and `#[test]`")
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
            expr = self.parse_expr()
            if isinstance(expr, A.IntLit) and not expr.suffix:
                n = str(expr.value)
            else:
                # Retain a real expression and its span until constants have
                # been collected. The placeholder cannot be a Rust name.
                n = f"@{self.source_index}.{self.i}"
                self._lengths[n] = expr
            self.expect("]")
            return f"[{elem};{n}]"
        if self.at("&"):
            self.eat("&")
            if self.at("LIFETIME"):
                self.eat("LIFETIME")   # labels are retained separately on function signatures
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
            self.expect(")")
            return items[0] if len(items) == 1 and not trailing else compact_tuple(items)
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
        if self.peek().kind in ("SELF", "CRATE"):
            if self.peek(1).kind != "::":
                raise CompileError(f"expected type, found module `{self.peek().text}`",
                                   code="E0573", span=self.peek().span)
            first = self.eat().text
        else:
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
    def _reference_regions(self, start):
        """Retain the outer-to-inner lifetime labels erased from type strings."""
        return tuple(self.toks[i + 1].text if self.toks[i + 1].kind == "LIFETIME"
                     and self.toks[i + 1].text != "'_" else ""
                     for i in range(start, self.i) if self.toks[i].kind == "&")

    def _lifetime_arguments(self, start):
        """Lifetime arguments on aliases survive canonical type formatting."""
        return tuple(self.toks[i].text if self.toks[i].text != "'_" else ""
                     for i in range(start, self.i) if self.toks[i].kind == "LIFETIME"
                     and self.toks[i-1].kind in ("<", ","))

    def _lifetime_params(self, start):
        names, edges = set(), set()
        if start == self.i:
            return names, edges
        for i in range(start + 1, self.i):
            token = self.toks[i]
            if token.kind != "LIFETIME" or self.toks[i - 1].kind not in ("<", ","):
                continue
            names.add(token.text)
            j = i + 1
            if j < self.i and self.toks[j].kind == ":":
                j += 1
                while j < self.i and self.toks[j].kind == "LIFETIME":
                    edges.add((token.text, self.toks[j].text))
                    j += 1
                    if j >= self.i or self.toks[j].kind != "+":
                        break
                    j += 1
        return names, edges

    def parse_fn(self, allows=None, visibility="private"):
        start = self.peek()
        is_const = False
        if self.at("CONST"):
            self.eat("CONST")
            is_const = True
        self.expect("FN")
        name = self.expect("IDENT").text
        generic_start = self.i
        tparams = self.parse_tparams()
        lifetime_params, outlives = self._lifetime_params(generic_start)
        self.expect("(")
        params = []
        if not self.at(")"):
            while True:
                begin = self.i
                param = self.parse_param()
                param.regions = self._reference_regions(begin)
                param.lifetime_args = self._lifetime_arguments(begin)
                params.append(param)
                if self.at(","):
                    self.eat(",")
                    if self.at(")"):
                        break
                    continue
                break
        self.expect(")")
        ret, regions, output_lifetimes = "()", (), ()
        if self.at("->"):
            self.eat("->")
            begin = self.i
            ret = self.parse_type()
            regions = self._reference_regions(begin)
            output_lifetimes = self._lifetime_arguments(begin)
        tparams = self.parse_where(tparams)
        body = self.parse_block()
        # FnInfo shares its body with the parsed declaration even when
        # `self` is split out of the ordinary parameters of a method.
        body.borrow_signature = (tuple(p.regions for p in params), regions)
        body.output_lifetimes = output_lifetimes
        body.lifetime_params = lifetime_params
        body.outlives = outlives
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
                if b.startswith(("std::fmt::", "fmt::")):
                    b = b.rsplit("::", 1)[-1]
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
            if self.at("LIFETIME"):
                self.eat("LIFETIME")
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
        if self.at(";"):
            self.eat(";")
            return A.StructDecl(name, [], span=_span(start), tparams=tparams, unit=True,
                                derives=list(derives or []), allows=list(allows or []),
                                visibility=visibility)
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
        variant_fields = {}
        default_variant = None
        while not self.at("}"):
            attrs = self.parse_attrs()["attrs"]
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
            elif self.at("{"):
                self.eat("{")
                names, args = [], []
                while not self.at("}"):
                    names.append(self.expect("IDENT").text)
                    self.expect(":")
                    args.append(self.parse_type())
                    if not self.at(","):
                        break
                    self.eat(",")
                self.expect("}")
                variant_fields[vname] = names
            if self.config is None or self.config.enabled(attrs):
                for attr in attrs:
                    if attr.name == "default":
                        if "Default" not in (derives or ()):
                            raise CompileError("cannot find attribute `default` in this scope", span=attr.span)
                        if args is not None:
                            raise CompileError("the `#[default]` attribute may only be used on unit enum variants",
                                               span=attr.span)
                        if default_variant is not None:
                            raise CompileError("multiple declared defaults", span=attr.span)
                        default_variant = vname
                variants.append((vname, args))
            else:
                variant_fields.pop(vname, None)
            if self.at(","):
                self.eat(",")
                continue
            break
        self.expect("}")
        return A.EnumDecl(name, variants, span=_span(start), tparams=tparams,
                          variant_fields=variant_fields, default_variant=default_variant,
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
        generic_start = self.i
        tparams = self.parse_tparams()
        lifetimes, bounds = self._lifetime_params(generic_start)
        first_tok = self.expect("IDENT")
        first = first_tok.text
        while self.at("::"):
            self.eat()
            first += "::" + self.expect("IDENT").text
        if first in ("std::fmt::Display", "std::fmt::Debug", "fmt::Display", "fmt::Debug"):
            first = first.rsplit("::", 1)[-1]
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
            for method in methods:
                method.body.lifetime_params.update(lifetimes)
                method.body.outlives.update(bounds)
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
        for method in methods:
            method.body.lifetime_params.update(lifetimes)
            method.body.outlives.update(bounds)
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
            if t.kind == "WHILE":
                stmts.append(self.parse_while())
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
            # A bare block can end a statement without `;`. In particular
            # `if cond { return x; } -x` ends with a unary minus. A dot or
            # question mark instead continues the expression after the block.
            if t.kind in ("{", "IF", "MATCH", "LOOP"):
                e = self.parse_loop() if t.kind == "LOOP" else self.parse_primary(True)
                if self.peek().kind in (".", "?"):
                    self._postfix_base = e
                    e = self.parse_expr()
            else:
                e = self.parse_expr()
            if self.at(";"):
                self.eat(";")
                stmts.append(e if isinstance(e, (A.Loop, A.Break, A.Continue)) else A.ExprStmt(e, span=_span(t)))
            elif self.at("}"):
                tail = e
                break
            elif isinstance(e, (A.IfExpr, A.IfLetExpr, A.MatchExpr, A.BlockExpr, A.Loop)):
                stmts.append(e if isinstance(e, (A.Loop, A.Break, A.Continue)) else A.ExprStmt(e, span=_span(t)))
            else:
                self.error("expected `;`", self.peek())
        close = self.expect("}")
        return A.Block(stmts, tail, span=_span(open_tok, close))

    def parse_let(self):
        start = self.expect("LET")
        pat = self.parse_pat_single()
        name, mutable = None, False
        if isinstance(pat, A.PatIdent) and not pat.is_ref and pat.subpat is None:
            name, mutable, pat = pat.name, pat.is_mut, None
        elif isinstance(pat, A.PatWild):
            name, pat = "_", None
        ty = None
        if self.at(":"):
            self.eat(":")
            ty = self.parse_type()
        if self.at(";"):
            if pat is not None:
                self.error("destructuring without an initializer is not supported", start)
            self.eat(";")
            return A.Let(name, ty, None, mutable, span=_span(start))
        self.expect("=")
        value = self.parse_expr()
        otherwise = None
        if self.at("ELSE"):
            self.eat("ELSE")
            otherwise = self.parse_block()
        self.expect(";")
        return A.Let(name, ty, value, mutable, span=_span(start), pat=pat, else_block=otherwise)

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
        pat = self.parse_pat_single()
        var = (pat.name if isinstance(pat, A.PatIdent) and not pat.is_ref
               and not pat.is_mut and pat.subpat is None else None)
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

    RANGE_TERMS = (",", ")", "]", "}", ";", "EOF")

    def parse_range(self, allow_struct):
        if self.at("..") or self.at("..="):
            start_tok = self.peek()
            incl = self.at("..=")
            self.eat("..=" if incl else "..")
            if self.peek().kind in self.RANGE_TERMS or (not allow_struct and self.at("{")):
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
            if self.peek().kind in self.RANGE_TERMS or (not allow_struct and self.at("{")):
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
        if t.kind == "LOOP":
            return self.parse_loop()
        if t.kind == "BREAK":
            self.eat("BREAK")
            value = None if self.peek().kind in (",", "}", ")", ";", "]") else self.parse_expr(allow_struct)
            return A.Break(span=_span(t), value=value)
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
        output = None
        if self.at("->"):
            self.eat("->")
            output = self.parse_type()
            block = self.parse_block()
            body = A.BlockExpr(block, span=block.span)
        else:
            body = self.parse_expr()
        return A.Closure(params, body, span=_span(start), move=move, return_type=output)

    def parse_closure_param(self):
        t = self.peek()
        if t.kind in ("(", "&", "&&") or (
                t.kind == "IDENT" and self.peek(1).kind in ("{", "(", "::")):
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

    def parse_turbofish(self):
        """Parse explicit type arguments in expression paths, including `_`."""
        if not self.at("::") or self.peek(1).kind != "<":
            return None
        self.eat("::")
        self.eat("<")
        args = []
        while self.peek().kind not in (">", ">="):
            if self.at("LIFETIME"):
                self.eat("LIFETIME")
            else:
                args.append(self.parse_type())
            if not self.at(","):
                break
            self.eat(",")
        self.expect(">")
        return args or None

    def parse_postfix(self, allow_struct):
        if self._postfix_base is None:
            e = self.parse_primary(allow_struct)
        else:
            e, self._postfix_base = self._postfix_base, None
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
                targs = self.parse_turbofish()
                if targs and not self.at("("):
                    self.error("field expressions cannot have generic arguments", name_tok)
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
        if t.kind == "BYTE_STR":
            self.eat()
            return A.ByteStrLit(t.value, span=_span(t))
        if t.kind == "BYTE":
            self.eat()
            return A.IntLit(t.value, suffix="u8", span=_span(t))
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
        if t.kind in ("SELF", "SELFTYPE", "CRATE", "IDENT"):
            self.eat()
            if t.kind == "IDENT" and self.at("!"):
                return self.parse_macro(t.text, t)
            parts = [t.text]
            owner_args = None
            args = self.parse_turbofish()
            while self.at("::"):
                if owner_args is not None:
                    self.error("generic arguments are only supported on the type and final item")
                owner_args = args
                self.eat("::")
                parts.append(self.expect("IDENT").text)
                args = self.parse_turbofish()
            if self.at("{") and allow_struct and (t.kind != "SELF" or len(parts) > 1):
                if owner_args is not None and args is not None:
                    self.error("type arguments specified twice in a struct path", t)
                lit = self.parse_struct_lit("::".join(parts), t)
                lit.turbofish = owner_args or args
                return lit
            if len(parts) == 1:
                return A.Ident(parts[0], span=_span(t), turbofish=args)
            return A.Path(parts, span=_span(t), turbofish=args, owner_args=owner_args)
        self.error(f"expected expression, found `{_show(t)}`", t)

    def parse_struct_lit(self, name, start):
        self.expect("{")
        fields = []
        update = None
        while not self.at("}"):
            if self.at(".."):
                self.eat("..")
                update = self.parse_expr()
                break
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
        return A.StructLit(name, fields, span=_span(start), update=update)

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
        if t.kind == "&&":
            self.eat()
            nested = A.PatRef(self.parse_pat_single(), span=_span(t))
            return A.PatRef(nested, span=_span(t))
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
        if t.kind in ("IDENT", "SELFTYPE", "CRATE", "SELF"):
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
                if self.at("{"):
                    return self.parse_record_pattern(parts, t)
                sub = self.parse_pat_sub() if self.at("(") else []
                return A.PatPath(parts, sub, span=_span(t))
            if self.peek(1).kind == "{":
                self.eat()
                return self.parse_record_pattern([name], t)
            if self.peek(1).kind == "(":
                self.eat()
                sub = self.parse_pat_sub()
                return A.PatPath([name], sub, span=_span(t))
            self.eat()
            return A.PatIdent(name, span=_span(t))
        if t.kind in ("INT", "BYTE"):
            self.eat()
            pat = A.PatLit("int", t.value, span=_span(t))
            pat.byte = t.kind == "BYTE"
            return pat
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

    def parse_record_pattern(self, parts, start):
        self.expect("{")
        fields, patterns = [], []
        rest = False
        while not self.at("}"):
            if self.at(".."):
                self.eat("..")
                rest = True
                break
            if self.at("IDENT") and self.peek(1).kind == ":":
                name = self.eat().text
                self.eat(":")
                sub = self.parse_pattern()
            else:
                sub = self.parse_pat_single()
                if not isinstance(sub, A.PatIdent):
                    self.error("expected a binding or a named field pattern")
                name = sub.name
            fields.append(name)
            patterns.append(sub)
            if not self.at(","):
                break
            self.eat(",")
        close = self.expect("}")
        return A.PatPath(parts, patterns, span=_span(start, close),
                         field_names=fields, rest=rest)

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
    def _format_args(self):
        args, names = [], {}
        while self.at(","):
            self.eat(",")
            if self.at(")"):
                break
            if self.at("IDENT") and self.peek(1).kind == "=":
                key = self.eat()
                self.eat("=")
                if key.text in names:
                    self.error(f"duplicate argument named `{key.text}`", key)
                names[key.text] = len(args)
            elif names:
                self.error("positional arguments cannot follow named arguments")
            args.append(self.parse_expr())
        return args, list(names.items()), self.expect(")")

    def _string_argument(self):
        if self.at("STR"):
            return self.eat("STR").value
        if self.at("IDENT") and self.peek(1).kind == "!":
            start = self.eat()
            expr = self.parse_macro(start.text, start)
            if isinstance(expr, A.StrLit):
                return expr.value
        self.error("the format string must be a string literal (no runtime format strings)")

    def parse_macro(self, name, start):
        self.expect("!")
        if name in ("include_str", "include_bytes", "concat", "stringify"):
            from .literal_macros import parse_literal
            return parse_literal(self, name, start)
        if name in ("cfg", "env", "line", "column", "file"):
            config = self.config or BuildConfig()
            self.expect("(")
            if name == "cfg":
                value = config.matches(self._cfg_predicate())
                expr = A.BoolLit(value, span=_span(start))
            elif name == "env":
                key = self.expect("STR").value
                value = config.metadata(key)
                if value is None:
                    self.error(f"environment variable `{key}` not defined at compile time", start)
                expr = A.StrLit(value, span=_span(start))
            elif name == "file":
                expr = A.StrLit(start.file, span=_span(start))
            else:
                expr = A.IntLit(start.line if name == "line" else start.col,
                                span=_span(start), suffix="u32")
            if self.at(","):
                self.eat(",")
            self.expect(")")
            return expr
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
            fmt = self._string_argument()
            args, names, close = self._format_args()
            return A.WriteMacro(target, fmt, args, newline, span=_span(start, close),
                                format_names=names)

        debug_only = name in ("debug_assert", "debug_assert_eq", "debug_assert_ne")
        if debug_only:
            name = name[6:]
        if name not in ("println", "print", "eprintln", "eprint", "format", "panic",
                        "unreachable", "todo", "unimplemented", "assert", "assert_eq", "assert_ne"):
            raise CompileError(f"cannot find macro `{name}!` in this scope",
                               span=_span(start))
        if not self.at("("):
            self.error(f"expected `(` after `{name}!`")
        self.eat("(")
        if name in ("assert", "assert_eq", "assert_ne"):
            need = 1 if name == "assert" else 2
            exps = []
            while len(exps) < need and not self.at(")"):
                exps.append(self.parse_expr())
                if len(exps) == need or not self.at(","):
                    break
                self.eat(",")
            if len(exps) < need:
                got = len(exps)
                raise CompileError(
                    f"this macro takes at least {need} argument{'s' if need != 1 else ''} "
                    f"but {got} {'were' if got != 1 else 'was'} supplied",
                    code="E0061", span=_span(start),
                    labels=[Label(_span(start), f"expected at least {need} argument{'s' if need != 1 else ''}, found {got}", True)])
            if self.at(","):
                self.eat(",")
            elif not self.at(")"):
                self.error("expected `,` or `)`")
            if self.at(")"):
                self.eat()
                return A.Macro(name, None, exps, span=_span(start), debug_only=debug_only)
        else:
            exps = []
        prefixes = {"unreachable": "internal error: entered unreachable code",
                    "todo": "not yet implemented", "unimplemented": "not implemented"}
        if self.at(")") and (name in ("println", "eprintln", "panic") or name in prefixes):
            self.eat()
            if name in prefixes:
                return A.Macro("panic", prefixes[name], [], span=_span(start))
            return A.Macro(name, None, [], span=_span(start))
        fmt = self._string_argument()
        if name in prefixes:
            fmt = prefixes[name] + ": " + fmt
            name = "panic"
        args, names, close = self._format_args()
        return A.Macro(name, fmt, exps + args, span=_span(start, close), format_names=names,
                       debug_only=debug_only)


def _show(t: Token):
    if t.kind == "EOF":
        return "EOF"
    return t.text or t.kind
