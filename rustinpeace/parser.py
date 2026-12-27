"""Hand-written recursive-descent parser for the rustinpeace Rust subset.

Yes, a hand-written recursive descent parser -- because that is how the real
ones (rustc, ruff, rustpython) do it, and because it gives us nice spans for
the diagnostics.
"""
from contextlib import contextmanager

from . import ast_nodes as A
from .builtin_traits import DERIVABLE
from .configuration import BuildConfig
from .diagnostics import CompileError, Label
from .lexer import Token
from .types import compact_tuple


# All 12 integer widths (i8..i128, isize, u8..u128, usize) and f32/f64 are
# preserved directly in the AST (no longer collapsed to i64/f64).
PRIM_ALIASES = {}


_NUM_SUFFIXES = (
    "usize", "isize", "u128", "i128", "u64", "i64",
    "u32", "i32", "u16", "i16", "u8", "i8", "f32", "f64",
)


def _num_suffix(text: str) -> str:
    if len(text) < 3:  # Shortest suffixed literals are 0u8 and 0i8.
        return ""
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
        self._region_bounds = None
        self._pointer_regions = set()

    # ------------------------------------------------------------- utilities
    def peek(self, k=0):
        i = self.i + k
        return self.toks[i] if i < len(self.toks) else self.toks[-1]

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
        attrs = self.parse_attrs(inner=True)
        no_std = any(a.name == "no_std" for a in attrs["attrs"])
        return A.Program(self._module_body("EOF", attrs), no_std=no_std)

    def _module_body(self, stop, attrs=None):
        """Inner attributes govern this module, not the first declaration."""
        if attrs is None:
            attrs = self.parse_attrs(inner=True)
            for a in attrs["attrs"]:
                if a.name in ("no_std", "crate_name", "crate_type"):
                    raise CompileError(f"`{a.name}` applies only to the crate root", span=a.span)
        if not (self.config or BuildConfig()).enabled(attrs["attrs"]):
            # Keep the enclosing delimiter for the caller. Do not resolve
            # imports, includes or external modules from an inactive body.
            while not self.at(stop) and not self.at("EOF"):
                if self.peek().kind in ("(", "[", "{"):
                    self._read_balanced_delim()
                elif self.peek().kind in (")", "]", "}"):
                    self.error("unexpected closing delimiter in disabled module")
                else:
                    self.eat()
            return []
        items = self.parse_items(stop)
        if attrs["allows"]:
            for item in items:
                item.allows = attrs["allows"] + getattr(item, "allows", [])
        return items

    def parse_items(self, stop, *, in_block=False):
        items = []
        while not self.at(stop):
            if in_block and (not self.starts_block_item() or (items and self.at("#"))):
                break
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
            if in_block and t.kind in ("MOD", "EXTERN"):
                self.error("block-local modules and extern crates are not supported", t)
            macro_use = any(a.name == "macro_use" for a in attrs["attrs"])
            if macro_use and t.kind not in ("MOD", "EXTERN"):
                self.error("`macro_use` applies only to modules and extern crates", t)
            if any(a.name == "macro_export" for a in attrs["attrs"]) and t.text != "macro_rules":
                self.error("`macro_export` requires a macro definition", t)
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
                                       for i in range(start, self.i) if self.toks[i].kind == "&"
                                       and i not in self._pointer_regions]
                self.expect(";")
                items.append(alias)
            elif t.kind in ("STRUCT", "ENUM"):
                edges = set()
                with self._region_scope(edges):
                    parse = self.parse_struct if t.kind == "STRUCT" else self.parse_enum
                    items.append(parse(derives, allows, visibility=vis))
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
                module.macro_use = macro_use
                module.allows = allows
                if paths:
                    module.source_path = paths[0].value
                items.append(module)
            elif t.kind == "EXTERN":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                crate = self.parse_extern_crate(allows=allows)
                crate.visibility = vis
                crate.macro_use = macro_use
                items.append(crate)
            elif t.kind == "IDENT" and t.text == "macro_rules" and self.peek(1).kind == "!":
                if derives:
                    self.error("`#[derive(...)]` is only supported on structs and enums in this compiler", t)
                items.append(self.parse_macro_rules(attrs=allows))
            elif t.text == "compile_error" and self.peek(1).kind == "!":
                self._compile_error()
            elif t.text == "async" and self.peek(1).kind == "FN":
                raise CompileError("async functions are not supported by RustInPeace", span=t.span,
                                   note="the Python backend has no Rust future executor")
            else:
                self.error(
                    f"expected item (fn, struct, enum, type, impl, trait, const, static, use, mod, extern crate), found `{_show(t)}`", t)
            lengths, self._lengths = self._lengths, parent_lengths
            for item in items[item_start:]:
                if lengths:
                    item.array_lengths = lengths
                if isinstance(item, (A.StructDecl, A.EnumDecl)):
                    begin = token_start + 2
                    item.lifetime_params, item.outlives = self._lifetime_params(begin)
                    item.outlives.update(edges)
                    item.field_regions = []
                    for i in range(token_start + 2, self.i):
                        tok, nxt = self.toks[i], self.toks[i + 1]
                        if tok.kind == "LIFETIME" and tok.text not in ("'static", "'_") and tok.text not in item.lifetime_params:
                            raise CompileError(f"use of undeclared lifetime name `{tok.text}`",
                                               code="E0261", span=tok.span)
                        if (tok.kind == "&" and i not in self._pointer_regions
                                and self.toks[i - 1].kind in (":", "(", ",", "<", "[", "&", "MUT", "LIFETIME", "PUB")):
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
        items = self._module_body("}")
        close = self.expect("}")
        return A.ModDecl(name_tok.text, items, span=_span(start, close), visibility=visibility)

    def _compile_error(self):
        start = self.eat()
        self.expect("!")
        _, tokens, close = self._read_balanced_delim()
        if tokens and tokens[-1].kind == ",":
            tokens.pop()
        parser = Parser([*tokens, self.toks[-1]], config=self.config,
                        read_asset=self.read_asset, source_index=self.source_index)
        message = parser._string_argument()
        if not parser.at("EOF"):
            self.error("compile_error! expects exactly one string", start)
        raise CompileError(message, span=_span(start, close))

    def _skip_inactive_statement(self):
        """Skip a disabled expression without expanding includes or checking names."""
        block_like = self.peek().kind in ("{", "IF", "WHILE", "FOR", "LOOP", "MATCH", "UNSAFE")
        while not self.at("EOF") and not self.at("}"):
            if self.at(";"):
                self.eat()
                return
            if self.peek().kind in ("(", "[", "{"):
                brace = self.at("{")
                self._read_balanced_delim()
                if brace and block_like and self.peek().kind not in ("ELSE", ".", "?"):
                    return
            elif self.peek().kind in (")", "]"):
                self.error("mismatched delimiter in disabled statement")
            else:
                self.eat()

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

    def _disabled_member(self, close, *, expr=False, arm=False, attrs=None):
        """Consume attributes and skip a disabled comma-separated declaration.

        Leave the delimiter to the list parser. Generic argument lists can
        contain commas even outside a bracketed token tree.
        """
        if attrs is None:
            if not self.at("#"):
                return False
            attrs = self.parse_attrs()["attrs"]
        if self.config is None or self.config.enabled(attrs):
            return False
        depth = 0
        while not self.at("EOF"):
            if self.at(close) or (not depth and self.at(",")):
                return True
            if arm and self.at("=>") and self.peek(1).kind == "{":
                self.eat()
                self._read_balanced_delim()
                return True
            if self.peek().kind in ("(", "{", "["):
                self._read_balanced_delim()
            elif self.at("<") and (not expr or depth or self.toks[self.i - 1].kind == "::"):
                self.eat()
                depth += 1
            elif self.at(">") and depth:
                self.eat()
                depth -= 1
            elif self.peek().kind in (")", "]", "}"):
                self.error("unexpected closing delimiter in disabled member")
            else:
                self.eat()
        self.error("unterminated disabled member")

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

    HINT_ATTRS = frozenset(("inline", "cold", "must_use", "doc", "cfg", "test", "ignore",
                            "should_panic", "default", "macro_use", "macro_export", "no_std",
                            "crate_name", "crate_type", "deprecated", "rustfmt::skip"))

    LINT_LEVELS = ("allow", "warn", "deny", "forbid")

    def _attribute(self, start, *, active=True):
        """Expand nested cfg_attr lists before resolving active attributes."""
        token = self.expect("IDENT")
        name = token.text
        if name == "rustfmt" and self.at("::"):
            self.eat()
            name += "::" + self.expect("IDENT").text
        if name == "cfg_attr":
            self.expect("(")
            predicate = self._cfg_predicate()
            if not self.at(","):
                self.error("cfg_attr expects a predicate and an attribute", start)
            self.eat()
            enabled = active and (self.config or BuildConfig()).matches(predicate)
            selected = []
            while not self.at(")"):
                selected.extend(self._attribute(self.peek(), active=enabled))
                if not self.at(","):
                    break
                self.eat()
            self.expect(")")
            return selected
        attr = A.Attr(name, span=_span(start))
        if self.at("="):
            self.eat()
            tok = self.peek()
            if name == "doc" and tok.kind == "IDENT" and self.peek(1).kind == "!":
                # Defer reading external files until every cfg is known.
                begin = self.i
                self.eat()
                self.eat()
                self._read_balanced_delim()
                attr.literal_tokens = self.toks[begin:self.i]
            elif tok.kind == "STR":
                attr.value = self.eat().value
            elif name == "path":
                self.error("expected a string literal for the module path", tok)
            elif name in ("doc", "crate_name", "crate_type", "must_use", "ignore"):
                self.error(f"expected a string literal for `{name}`", tok)
            elif tok.kind in ("INT", "FLOAT", "CHAR", "IDENT"):
                attr.value = self.eat().value if tok.kind != "IDENT" else self.eat().text
            else:
                self.error("expected literal value after `=` in attribute")
        elif self.at("("):
            known = self.HINT_ATTRS | set(self.LINT_LEVELS) | {"derive", "path"}
            if name in ("doc", "deprecated") or not active or name not in known:
                self._read_balanced_delim()
            else:
                self.eat()
                while not self.at(")"):
                    if name == "cfg":
                        attr.args.append(self._cfg_predicate())
                    elif name == "should_panic":
                        key = self.expect("IDENT")
                        if key.text != "expected" or attr.value is not None:
                            self.error('expected `expected = "message"` in should_panic', key)
                        self.expect("=")
                        attr.value = self.expect("STR").value
                    else:
                        part = self.expect("IDENT").text
                        while self.at("::") and name in self.LINT_LEVELS:
                            self.eat()
                            part += "::" + self.expect("IDENT").text
                        if name in self.LINT_LEVELS and part == "reason" and self.at("="):
                            self.eat()
                            self.expect("STR")
                        else:
                            attr.args.append(part)
                    if not self.at(","):
                        break
                    self.eat()
                self.expect(")")
        return [attr] if active else []

    def parse_attrs(self, *, inner=False):
        raw = []
        while self.at("#") and (self.peek(1).kind == "!") == inner:
            start = self.eat()
            if inner:
                self.expect("!")
            self.expect("[")
            raw.extend(self._attribute(start))
            self.expect("]")
        if self.config is not None and not self.config.enabled(raw):
            return {"derives": [], "allows": [], "attrs": raw}
        root_only = ("no_std", "crate_name", "crate_type")
        for attr in raw:
            if inner and attr.name not in self.LINT_LEVELS + ("cfg", "doc") + root_only:
                raise CompileError(f"unsupported inner attribute `{attr.name}`", span=attr.span)
            if attr.name in root_only and not inner:
                raise CompileError(f"`{attr.name}` requires an inner attribute", span=attr.span)
            if attr.name == "no_std" and (attr.args or attr.value is not None):
                raise CompileError("no_std does not accept arguments", span=attr.span)
            if attr.name == "crate_type" and attr.value not in ("lib", "rlib"):
                raise CompileError("unsupported crate type", span=attr.span)
            if attr.name == "crate_name":
                value = attr.value
                if not value or not all(c.isalnum() or c == "_" for c in value):
                    raise CompileError("invalid crate name", span=attr.span)
                if self.config and self.config.crate and value != self.config.crate:
                    raise CompileError("crate name does not match the build target", span=attr.span)
            if hasattr(attr, "literal_tokens") and self.read_asset is not None:
                # Expansion may inspect the same metadata before file loading.
                parser = Parser([*attr.literal_tokens, self.toks[-1]], config=self.config,
                                source_index=self.source_index, read_asset=self.read_asset)
                attr.value = parser._string_argument()
                del attr.literal_tokens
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
            elif a.name in self.LINT_LEVELS:
                if not a.args and a.value is None:
                    raise CompileError(
                        f"attribute `{a.name}` needs arguments, e.g. `#[{a.name}(...)]`",
                        span=a.span)
                for nm in a.args:
                    allows.append(nm if a.name == "allow" else (a.name, nm))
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
    def _split_pair(self):
        """Split && or << in a type or prefix context, preserving both spans.

        Keeping separate tokens lets signature analysis distinguish the
        elided outer lifetime from a label following the second ampersand.
        """
        t = self.peek()
        c = t.text[0]
        self.toks[self.i:self.i + 1] = [
            Token(c, c, None, t.line, t.col, t.line, t.col + 1, t.file),
            Token(c, c, None, t.line, t.col + 1, t.end_line, t.end_col, t.file),
        ]

    def _parse_fn_pointer(self):
        start = self.i
        self.eat("FN")
        self.expect("(")
        args, inputs = [], []
        while not self.at(")"):
            if not self._disabled_member(")"):
                # Names on bare function pointer inputs are documentation.
                # They do not contribute to the type's identity.
                if self.at("IDENT") and self.peek(1).kind == ":":
                    self.eat()
                    self.eat(":")
                begin = self.i
                args.append(self.parse_type())
                inputs.extend(self._reference_regions(begin))
            if not self.at(","):
                break
            self.eat()
        self.expect(")")
        ret = "()"
        if self.at("->"):
            self.eat("->")
            begin = self.i
            ret = self.parse_type()
            if "" in self._reference_regions(begin) and not (
                    len(inputs) == 1 or (inputs and all(inputs) and len(set(inputs)) == 1)):
                raise CompileError("missing lifetime specifier", code="E0106",
                                   span=self.toks[begin].span)
        # Elided lifetimes in fn(&T)->&T are bound by the function pointer,
        # and are independent of the signature that contains it.
        self._pointer_regions.update(i for i in range(start, self.i)
                                     if self.toks[i].kind == "&")
        return f"fn({','.join(args)})->{ret}"

    def parse_type(self, *, associated=None):
        if self.at("<"):
            self.eat()
            owner = self.expect("IDENT").text
            self.expect("AS")
            trait = self.expect("IDENT").text
            while self.at("::"):
                self.eat()
                trait += "::" + self.expect("IDENT").text
            self.expect(">")
            self.expect("::")
            field = self.expect("IDENT").text
            return f"<{owner} as {trait}>::{field}"
        if self.at("IMPL"):
            raise CompileError("`impl Trait` types are not supported by RustInPeace",
                               span=self.peek().span, help="use a concrete type where possible")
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
        if self.at("&&"):
            self._split_pair()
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
            return self._parse_fn_pointer()
        if self.peek().text == "dyn" and not self.at("<"):
            self.eat("IDENT")
            first = self.expect("IDENT").text
            segs = [first]
            while self.at("::"):
                self.eat("::")
                segs.append(self.expect("IDENT").text)
            name = PRIM_ALIASES.get(first, first) if len(segs) == 1 else "::".join(segs)
            return "dyn " + name
        if self.at("::"):
            self.eat("::")
            first = "::" + self.expect("IDENT").text
        elif self.peek().kind in ("SELF", "CRATE"):
            if self.peek(1).kind != "::":
                raise CompileError(f"expected type, found module `{self.peek().text}`",
                                   code="E0573", span=self.peek().span)
            first = self.eat().text
        else:
            first = self.expect("IDENT").text
        segs = [first]
        while self.at("::") and self.peek(1).kind not in ("<", "<<"):
            self.eat("::")
            segs.append(self.expect("IDENT").text)
        if len(segs) == 1:
            name = PRIM_ALIASES.get(first, first)
        else:
            name = "::".join(segs)
        if self.at("::"):
            self.eat("::")
        if self.at("<<"):
            self._split_pair()
        if self.at("<"):
            self.eat("<")
            args = []
            while self.peek().kind not in (">", ">="):
                if self.at("LIFETIME"):
                    self.eat("LIFETIME")
                elif associated is not None and self.at("IDENT") and self.peek(1).kind == "=":
                    key = self.eat()
                    self.eat("=")
                    if key.text in associated:
                        raise CompileError(f"associated type `{key.text}` is already specified",
                                           code="E0719", span=key.span)
                    associated[key.text] = self.parse_type()
                else:
                    if associated:
                        self.error("type arguments must come before associated type bindings")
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
            if self.at("CONST"):
                raise CompileError("const generics are not supported by RustInPeace",
                                   span=self.peek().span,
                                   note="fixed array lengths can use named constants")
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
            param = A.TypeParam(name_tok.text, span=_span(name_tok))
            if self.at(":"):
                self.eat(":")
                param.bounds = self.parse_trait_bounds(param)
            out.append(param)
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
    @contextmanager
    def _region_scope(self, bounds):
        previous, self._region_bounds = self._region_bounds, bounds
        try:
            yield
        finally:
            self._region_bounds = previous

    def parse_region_bound(self):
        """Read a where-clause lifetime predicate, leaving its delimiter."""
        origin = self.expect("LIFETIME")
        if self._region_bounds is None:
            self.error("lifetime predicates are not supported here", origin)
        self.expect(":")
        while True:
            bound = self.expect("LIFETIME")
            self._region_bounds.add((origin.text, bound.text))
            if not self.at("+"):
                break
            self.eat("+")
            if self.at(",") or self.at("{"):
                break

    def _reference_regions(self, start):
        """Retain the outer-to-inner lifetime labels erased from type strings."""
        return tuple(self.toks[i + 1].text if self.toks[i + 1].kind == "LIFETIME"
                     and self.toks[i + 1].text != "'_" else ""
                     for i in range(start, self.i)
                     if self.toks[i].kind == "&" and i not in self._pointer_regions)

    def _lifetime_arguments(self, start):
        """Lifetime arguments on aliases survive canonical type formatting."""
        return tuple(self.toks[i].text if self.toks[i].text != "'_" else ""
                     for i in range(start, self.i) if self.toks[i].kind == "LIFETIME"
                     and self.toks[i-1].kind in ("<", ","))

    def _lifetime_params(self, start):
        names, edges = set(), set()
        if start == self.i or self.toks[start].kind != "<":
            return names, edges
        depth = 1
        for i in range(start + 1, self.i):
            token = self.toks[i]
            if token.kind in ("<", "(", "["):
                depth += 1
            elif token.kind in (">", ")", "]"):
                depth -= 1
                if depth == 0:
                    break
            if depth != 1 or token.kind != "LIFETIME" or self.toks[i - 1].kind not in ("<", ","):
                continue
            if token.text in ("'static", "'_"):
                raise CompileError(f"{token.text} cannot be used as a lifetime parameter name",
                                   code="E0262", span=token.span)
            if token.text in names:
                raise CompileError(f"the name `{token.text}` is already used for a generic parameter",
                                   code="E0403", span=token.span)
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
                if not self._disabled_member(")"):
                    begin = self.i
                    param = self.parse_param(anonymous=tparams)
                    if hasattr(param, "pattern"):
                        param.name = f"_$arg{len(params)}"
                    if param.name == "self" and params:
                        self.error("unexpected `self` parameter in function", self.toks[begin])
                    param.regions = self._reference_regions(getattr(param, "type_start", begin))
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
            if self.at("IMPL") and self.peek(1).text == "Iterator" and self._item_constraint(1):
                self.eat()
                self.eat()
                ret = f"Iter<{self._parse_item_constraint()}>"
            else:
                ret = self.parse_type()
            regions = self._reference_regions(begin)
            output_lifetimes = self._lifetime_arguments(begin)
        with self._region_scope(outlives):
            tparams = self.parse_where(tparams)
        pointer_lifetimes = tuple(
            self.toks[i + 1].text for i in range(generic_start, self.i)
            if i in self._pointer_regions and self.toks[i + 1].kind == "LIFETIME"
            and self.toks[i + 1].text != "'_")
        header_regions = {tok.text for tok in self.toks[generic_start:self.i]
                          if tok.kind == "LIFETIME" and tok.text != "'_"}
        body = self.parse_block()
        body.header_regions = header_regions
        # Bind destructured parameters in the same scope as the body.
        body.stmts[:0] = [A.Let(None, None, A.Ident(p.name, p.span), False,
                                span=p.span, pat=p.pattern)
                          for p in params if hasattr(p, "pattern")]
        # FnInfo shares its body with the parsed declaration even when
        # `self` is split out of the ordinary parameters of a method.
        body.borrow_signature = (tuple(p.regions for p in params), regions)
        body.output_lifetimes = output_lifetimes
        body.pointer_lifetimes = pointer_lifetimes
        body.lifetime_params = lifetime_params
        body.outlives = outlives
        return A.FnDecl(name, params, ret, body, span=_span(start), tparams=tparams,
                        allows=list(allows or []), is_const=is_const, visibility=visibility)

    def _item_constraint(self, offset=0):
        return (self.peek(offset + 1).kind == "<" and self.peek(offset + 2).text == "Item"
                and self.peek(offset + 3).kind == "=")

    def _parse_item_constraint(self):
        self.expect("<")
        self.expect("IDENT")
        self.expect("=")
        element = self.parse_type()
        if self.at(","):
            self.eat()
        self.expect(">")
        return element

    def parse_trait_bounds(self, param=None):
        """One grammar for inline, where-clause and supertrait constraints."""
        result = []
        while True:
            associated = {} if param is not None else None
            if self.at("?") and param is not None:
                marker = self.eat()
                if self.expect("IDENT").text != "Sized" or param.maybe_unsized:
                    self.error("expected a single relaxed `?Sized` bound", marker)
                param.maybe_unsized = True
                name = None
            elif self.at("LIFETIME") and param is not None:
                label = self.eat().text
                if label not in param.outlives:
                    param.outlives.append(label)
                name = None
            elif self.peek().text in ("Iterator", "IntoIterator") and self.peek(1).kind == "<":
                if not self._item_constraint():
                    self.error("expected an associated type constraint `Item = T`")
                trait = self.eat().text
                name = f"{trait}<{self._parse_item_constraint()}>"
            else:
                name = self.parse_type(associated=associated)
                if associated:
                    param.equalities.extend((name, k, v) for k, v in associated.items())
            if name in ("fmt::Display", "fmt::Debug"):
                name = name.rsplit("::", 1)[-1]
            if name and self.at("("):
                self.eat("(")
                args = []
                while not self.at(")"):
                    args.append(self.parse_type())
                    if not self.at(","):
                        break
                    self.eat(",")
                self.expect(")")
                name += "(" + ",".join(args) + ")"
                if self.at("->"):
                    self.eat("->")
                    name += "->" + self.parse_type()
            if name is not None:
                result.append(name)
            if not self.at("+"):
                return result
            self.eat("+")
            if self.peek().kind in {",", ">", "{", ";"}:
                return result

    def parse_where(self, tparams, *, supertraits=None):
        if not (self.at("IDENT") and self.peek().text == "where"):
            return tparams
        self.eat("IDENT")
        params = {tp.name: tp.bounds for tp in tparams}
        if supertraits is not None:
            params["Self"] = supertraits
        while self.peek().kind not in {"{", ";", "EOF", "="}:
            if self.at("LIFETIME"):
                self.parse_region_bound()
            else:
                token = self.peek()
                target = self.parse_type()
                self.expect(":")
                root = target.split("::", 1)[0]
                if root.startswith("&"):
                    root = root[5:] if root.startswith("&mut ") else root[1:]
                owner = next((p for p in tparams if p.name == root), None)
                if target in params:
                    dest = params[target]
                    bounds = self.parse_trait_bounds(owner)
                elif owner and (target in ("&" + root, "&mut " + root)
                                or target.startswith(root + "::") and target.count("::") == 1):
                    dest = owner.predicates.setdefault(target, [])
                    bounds = self.parse_trait_bounds()
                else:
                    raise CompileError(f"unsupported where predicate on `{target}`",
                                       span=_span(token))
                for bound in bounds:
                    if bound not in dest:
                        dest.append(bound)
            if not self.at(","):
                break
            self.eat(",")
        return tparams

    def parse_param(self, *, allow_pattern=True, anonymous=None):
        start = self.peek()
        if allow_pattern and (start.kind in ("[", "(", "&&", "::")
                or (start.kind == "IDENT" and self.peek(1).kind in ("(", "{", "::", "@"))
                or (start.kind == "&" and self.peek(1).kind in ("(", "[", "IDENT"))):
            pat = self.parse_pat_single()
            self.expect(":")
            begin = self.i
            param = A.Param("_", self.parse_type(), span=pat.span)
            param.type_start = begin
            param.pattern = pat
            return param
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
            elif self.at(":"):
                self.eat(":")
                ty = self.parse_type()
                if ty not in ("Self", "&Self", "&mut Self"):
                    raise CompileError(f"unsupported receiver type `{ty}`", span=start.span,
                                       help="use Self, &Self or &mut Self as the receiver type")
            else:
                ty = "Self"
            return A.Param("self", ty, mutable=(ty in ("&mut Self", "Self")),
                           span=_span(start, tok))
        name_tok = self.expect("IDENT")
        if is_ref:
            self.error("references in parameters are written in the type, as `x: &i64`", start)
        self.expect(":")
        if anonymous is not None and self.at("IMPL"):
            # Every argument-position impl Trait introduces a distinct slot.
            marker = self.eat()
            ty = f"__rp_opaque_{self.i}"
            while any(p.name == ty for p in anonymous):
                ty += "_"
            tp = A.TypeParam(ty, span=marker.span, anonymous=True)
            tp.bounds = self.parse_trait_bounds(tp)
            if not tp.bounds:
                self.error("at least one trait must be specified", marker)
            anonymous.append(tp)
        else:
            ty = self.parse_type()
        return A.Param(name_tok.text, ty, mutable=mut, span=_span(start))

    # -------------------------------------------------------------- struct
    def parse_struct(self, derives=None, allows=None, visibility="private"):
        start = self.expect("STRUCT")
        name = self.expect("IDENT").text
        generic_start = self.i
        tparams = self.parse_tparams()
        lifetimes = self._lifetime_arguments(generic_start)
        shared_fields = {}

        def field_type(key):
            begin = self.i
            ty = self.parse_type()
            if self.toks[begin].kind == "&" and self.toks[begin + 1].kind == "LIFETIME":
                label = self.toks[begin + 1].text
                if label in lifetimes and not ty.startswith("&mut "):
                    shared_fields[key] = lifetimes.index(label)
            return ty
        if not self.at("("):
            self.parse_where(tparams)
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
                if self._disabled_member(")"):
                    if self.at(","):
                        self.eat()
                    continue
                fvis = self.parse_visibility()
                fname = str(len(tfields))
                if fvis != "private":
                    field_vis[fname] = fvis
                tfields.append((fname, field_type(fname)))
                if self.at(","):
                    self.eat(",")
                    continue
                break
            self.expect(")")
            self.parse_where(tparams)
            if self.at(";"):
                self.eat(";")
            return A.StructDecl(name, tfields, span=_span(start), tparams=tparams, shared_fields=shared_fields,
                                derives=list(derives or []), allows=list(allows or []),
                                tuple=True, visibility=visibility, field_vis=field_vis)
        self.expect("{")
        fields = []
        while not self.at("}"):
            if self._disabled_member("}"):
                if self.at(","):
                    self.eat()
                continue
            fvis = self.parse_visibility()
            fname = self.expect("IDENT").text
            self.expect(":")
            fty = field_type(fname)
            fields.append((fname, fty))
            if fvis != "private":
                field_vis[fname] = fvis
            if self.at(","):
                self.eat(",")
                continue
            break
        self.expect("}")
        return A.StructDecl(name, fields, span=_span(start), tparams=tparams, shared_fields=shared_fields,
                            derives=list(derives or []), allows=list(allows or []),
                            visibility=visibility, field_vis=field_vis)

    # ---------------------------------------------------------------- enum
    def parse_enum(self, derives=None, allows=None, visibility="private"):
        start = self.expect("ENUM")
        name = self.expect("IDENT").text
        tparams = self.parse_tparams()
        self.parse_where(tparams)
        self.expect("{")
        variants = []
        variant_fields = {}
        default_variant = None
        while not self.at("}"):
            attrs = self.parse_attrs()["attrs"]
            if self._disabled_member("}", attrs=attrs):
                if self.at(","):
                    self.eat()
                continue
            vname = self.expect("IDENT").text
            args = None
            if self.at("("):
                self.eat("(")
                args = []
                while not self.at(")"):
                    if not self._disabled_member(")"):
                        args.append(self.parse_type())
                    if not self.at(","):
                        break
                    self.eat(",")
                self.expect(")")
            elif self.at("{"):
                self.eat("{")
                names, args = [], []
                while not self.at("}"):
                    if self._disabled_member("}"):
                        if self.at(","):
                            self.eat()
                        continue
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

        def parse_tree(prefix, absolute=False):
            if not prefix and self.at("::"):
                self.eat("::")
                absolute = True
            if self.at("{"):
                self.eat("{")
                out = []
                while not self.at("}"):
                    out.extend(parse_tree(prefix, absolute))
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
            segments = list(prefix) + [("::" if absolute else "") + seg()]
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

        entries = parse_tree([])
        semi = self.expect(";")
        span = _span(start, semi)
        # Keep path segments unqualified for UseDecl consumers. The resolver
        # needs the root marker separately to bypass local crate aliases.
        result = []
        for path, alias in entries:
            absolute = path[0].startswith("::")
            if absolute:
                path[0] = path[0][2:]
            result.append(A.UseDecl(path, span=span, alias=alias, allows=list(allow_list),
                                    visibility=visibility, absolute=absolute))
        return result

    # ---------------------------------------------------------------- trait
    def parse_trait(self, allows=None, visibility="private"):
        start = self.expect("TRAIT")
        name = self.expect("IDENT").text
        tparams = self.parse_tparams()
        supertraits = []
        if self.at(":"):
            self.eat(":")
            supertraits = self.parse_trait_bounds()
        self.parse_where(tparams, supertraits=supertraits)
        self.expect("{")
        methods = []
        assoc = []
        assoc_bounds = {}
        while not self.at("}"):
            mattrs = self.parse_attrs()
            if self.config is not None and not self.config.enabled(mattrs["attrs"]):
                self._skip_inactive_item()
                continue
            mvis = self.parse_visibility()
            if self.at("IDENT") and self.peek().text == "type":
                self.eat("IDENT")
                aname = self.expect("IDENT").text
                if aname in assoc:
                    raise CompileError(f"duplicate associated type `{aname}`", code="E0428", span=_span(start))
                if self.at(":"):
                    self.eat(":")
                    assoc_bounds[aname] = self.parse_trait_bounds()
                self.expect(";")
                assoc.append(aname)
                continue
            mstart = self.expect("FN")
            mname = self.expect("IDENT").text
            method_params = self.parse_tparams()
            self.expect("(")
            params = []
            if not self.at(")"):
                while True:
                    if not self._disabled_member(")"):
                        params.append(self.parse_param(allow_pattern=False, anonymous=method_params))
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
            self.parse_where(method_params)
            body = None
            if self.at("{"):
                body = self.parse_block()
            else:
                self.expect(";")
            methods.append(A.FnDecl(mname, params, ret, body, span=_span(mstart), tparams=method_params,
                                    visibility=mvis, allows=mattrs["allows"]))
        self.expect("}")
        return A.TraitDecl(name, methods, span=_span(start), allows=list(allows or []), assoc=assoc,
                           visibility=visibility, supertraits=supertraits, tparams=tparams,
                           assoc_bounds=assoc_bounds)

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
        if first in ("fmt::Display", "fmt::Debug"):
            first = first.rsplit("::", 1)[-1]
        first_args = []
        receiver_regions = []
        if self.at("<"):
            self.eat("<")
            while not self.at(">"):
                if self.at("LIFETIME"):
                    receiver_regions.append(self.eat("LIFETIME").text)
                else:
                    first_args.append(self.parse_type())
                if self.at(","):
                    self.eat(",")
                    continue
                break
            self.expect(">")
        if self.at("FOR"):
            self.eat("FOR")
            target_tok = self.expect("IDENT")
            target = target_tok.text
            target_args = []
            receiver_regions = []
            if self.at("<"):
                self.eat("<")
                while not self.at(">"):
                    if self.at("LIFETIME"):
                        receiver_regions.append(self.eat("LIFETIME").text)
                    else:
                        target_args.append(self.parse_type())
                    if self.at(","):
                        self.eat(",")
                        continue
                    break
                self.expect(">")
            with self._region_scope(bounds):
                self.parse_where(tparams)
            self.expect("{")
            methods = []
            assoc = {}
            while not self.at("}"):
                mattrs = self.parse_attrs()
                if self.config is not None and not self.config.enabled(mattrs["attrs"]):
                    self._skip_inactive_item()
                    continue
                if self.at("IDENT") and self.peek().text == "type":
                    self.eat("IDENT")
                    aname = self.expect("IDENT").text
                    self.expect("=")
                    aty = self.parse_type()
                    self.expect(";")
                    if aname in assoc:
                        raise CompileError(f"duplicate associated type `{aname}`", code="E0201", span=_span(start))
                    assoc[aname] = aty
                    continue
                mvis = self.parse_visibility()
                methods.append(self.parse_fn(allows=(allows or []) + mattrs["allows"],
                                             visibility=mvis))
            self.expect("}")
            for method in methods:
                method.body.lifetime_params.update(lifetimes)
                method.body.outlives.update(bounds)
                method.body.receiver_regions = tuple(receiver_regions)
            return A.ImplBlock(target, methods, span=_span(start), tparams=tparams,
                               args=target_args, trait_name=first, allows=list(allows or []),
                               assoc=assoc, trait_args=first_args)
        with self._region_scope(bounds):
            self.parse_where(tparams)
        self.expect("{")
        methods = []
        while not self.at("}"):
            mattrs = self.parse_attrs()
            if self.config is not None and not self.config.enabled(mattrs["attrs"]):
                self._skip_inactive_item()
                continue
            mvis = self.parse_visibility()
            methods.append(self.parse_fn(allows=(allows or []) + mattrs["allows"],
                                         visibility=mvis))
        self.expect("}")
        for method in methods:
            method.body.lifetime_params.update(lifetimes)
            method.body.outlives.update(bounds)
            method.body.receiver_regions = tuple(receiver_regions)
        return A.ImplBlock(first, methods, span=_span(start), tparams=tparams,
                           args=first_args, allows=list(allows or []))

    # --------------------------------------------------------------- blocks
    def starts_block_item(self):
        t = self.peek()
        return (t.kind in ("#", "USE", "FN", "STRUCT", "ENUM", "IMPL", "TRAIT",
                           "CONST", "STATIC", "PUB", "MOD", "EXTERN")
                or t.kind == "IDENT" and t.text == "type")

    def parse_block(self):
        open_tok = self.expect("{")
        parent_lengths, self._lengths = self._lengths, {}
        items = []
        stmts = []
        tail = None
        while not self.at("}"):
            if self.at("#"):
                before = self.i
                attrs = self.parse_attrs()
                if before == self.i:
                    self.error("unexpected inner attribute in block")
                if self.starts_block_item():
                    # Reuse normal item visibility, path and lint processing.
                    self.i = before
                elif self.config is not None and not self.config.enabled(attrs["attrs"]):
                    self._skip_inactive_statement()
                    continue
                elif any(a.name not in ("cfg", "doc") + self.LINT_LEVELS for a in attrs["attrs"]):
                    self.error("attribute does not apply to a statement")
            t = self.peek()
            if t.text == "compile_error" and self.peek(1).kind == "!":
                self._compile_error()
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
            if self.starts_block_item():
                declarations = self.parse_items("}", in_block=True)
                for item in declarations:
                    # Items are hoisted, but an illegal capture is diagnosed
                    # against the bindings in scope where the item was written.
                    item.statement_index = len(stmts)
                items.extend(declarations)
                continue
            # A bare block can end a statement without `;`. In particular
            # `if cond { return x; } -x` ends with a unary minus. A dot or
            # question mark instead continues the expression after the block.
            if t.kind in ("{", "IF", "MATCH", "LOOP", "UNSAFE"):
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
        block = A.Block(stmts, tail, span=_span(open_tok, close), items=items)
        if self._lengths:
            block.array_lengths = self._lengths
        self._lengths = parent_lengths
        return block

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
            from .pattern_ir import lower_assignment
            return lower_assignment(left, right)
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
        if self.at("&&"):
            self._split_pair()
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
        if t.kind in ("(", "[", "&", "&&") or (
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
            return A.ClosureParam(name=name_tok.text, ty=ty, mutable=True, span=_span(t))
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
                # Keep const widths out of type-name resolution. Other
                # method type arguments still go through parse_turbofish.
                width = None
                if (name_tok.text in ("as_chunks", "as_rchunks") and self.at("::")
                        and self.peek(1).kind == "<" and self.peek(2).kind == "INT"):
                    self.eat()
                    self.eat()
                    literal = self.eat()
                    if _num_suffix(literal.text) not in ("", "usize", None):
                        self.error("chunk width must be a usize", literal)
                    width = literal.value
                    if self.at(","):
                        self.eat()
                    self.expect(">")
                    targs = None
                else:
                    targs = self.parse_turbofish()
                if (targs or width is not None) and not self.at("("):
                    self.error("field expressions cannot have generic arguments", name_tok)
                if self.at("("):
                    args = self.parse_args()
                    e = A.MethodCall(e, name_tok.text, args, span=e.span, turbofish=targs)
                    if width is not None:
                        e.chunk_width = width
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
        while not self.at(")"):
            if not self._disabled_member(")", expr=True):
                args.append(self.parse_expr())
            if not self.at(","):
                break
            self.eat(",")
        self.expect(")")
        return args

    def parse_primary(self, allow_struct):
        t = self.peek()
        if t.kind == "UNSAFE":
            self.eat()
            result = A.BlockExpr(self.parse_block(), span=_span(t))
            result.unsafe = True
            return result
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
        if t.kind in ("SELF", "SELFTYPE", "CRATE", "IDENT", "::"):
            self.eat()
            if t.kind == "IDENT" and self.at("!"):
                return self.parse_macro(t.text, t)
            parts = ["::" + self.expect("IDENT").text] if t.kind == "::" else [t.text]
            owner_args = None
            args = self.parse_turbofish()
            while self.at("::"):
                if owner_args is not None:
                    self.error("generic arguments are only supported on the type and final item")
                owner_args = args
                self.eat("::")
                parts.append(self.expect("IDENT").text)
                args = self.parse_turbofish()
            if self.at("!") and len(parts) > 1:
                if owner_args is not None or args is not None:
                    self.error("generic arguments are not allowed in a macro path", t)
                expr = self.parse_macro(parts[-1], t)
                expr.prefix, expr.macro_name = parts[:-1], parts[-1]
                return expr
            if self.at("{") and allow_struct and (t.kind != "SELF" or len(parts) > 1):
                if owner_args is not None and args is not None:
                    self.error("type arguments specified twice in a struct path", t)
                lit = self.parse_struct_lit("::".join(parts), t)
                lit.turbofish = owner_args or args
                return lit
            if len(parts) == 1 and t.kind != "::":
                return A.Ident(parts[0], span=_span(t), turbofish=args)
            return A.Path(parts, span=_span(t), turbofish=args, owner_args=owner_args)
        self.error(f"expected expression, found `{_show(t)}`", t)

    def parse_struct_lit(self, name, start):
        self.expect("{")
        fields = []
        update = None
        while not self.at("}"):
            if self._disabled_member("}", expr=True):
                if self.at(","):
                    self.eat()
                continue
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
            if self._disabled_member("}", expr=True, arm=True):
                if self.at(","):
                    self.eat()
                continue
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
        if t.kind == "::":
            self.eat()
            parts = ["::" + self.expect("IDENT").text]
            while self.at("::"):
                self.eat()
                parts.append(self.expect("IDENT").text)
            if self.at("{"):
                return self.parse_record_pattern(parts, t)
            sub = self.parse_pat_sub() if self.at("(") else []
            return A.PatPath(parts, sub, span=_span(t))
        if t.kind == "[":
            return self.parse_slice_pattern()
        if t.kind == "&&":
            self._split_pair()
            return self.parse_pat_single()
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
        if t.kind in ("INT", "BYTE", "CHAR", "-", "..", "..="):
            lower = None if t.kind in ("..", "..=") else self._pattern_endpoint()
            if self.peek().kind not in ("..", "..="):
                return lower
            inclusive = self.eat().kind == "..="
            upper = None
            if self.peek().kind in ("INT", "BYTE", "CHAR", "-"):
                upper = self._pattern_endpoint()
            elif inclusive or lower is None:
                self.error("expected a range pattern endpoint")
            return A.PatRange(lower, upper, inclusive, span=_span(t, self.toks[self.i - 1]))
        if t.kind == "STR":
            self.eat()
            return A.PatLit("str", t.value, span=_span(t))
        if t.kind in ("TRUE", "FALSE"):
            self.eat()
            return A.PatLit("bool", t.kind == "TRUE", span=_span(t))
        self.error(f"expected pattern, found `{_show(t)}`", t)

    def _pattern_endpoint(self):
        t = self.eat()
        if t.kind == "CHAR":
            return A.PatLit("char", t.value, span=_span(t))
        number = self.expect("INT") if t.kind == "-" else t
        value = -number.value if t.kind == "-" else number.value
        pat = A.PatLit("int", value, span=_span(t, number))
        pat.suffix = "u8" if t.kind == "BYTE" else _num_suffix(number.text)
        return pat

    def parse_slice_pattern(self):
        start = self.expect("[")
        items, rest = [], None
        while not self.at("]"):
            begin = self.peek()
            # A named rest captures the whole middle, including zero elements.
            j = 1 if begin.text == "ref" else 0
            if self.peek(j).kind == "MUT":
                j += 1
            named = (self.peek(j).kind == "IDENT" and self.peek(j + 1).kind == "@"
                     and self.peek(j + 2).kind == "..")
            if named or self.at(".."):
                if rest is not None:
                    self.error("a slice pattern can contain only one `..`", begin)
                rest = len(items)
                if named:
                    by_ref = begin.text == "ref"
                    if by_ref:
                        self.eat()
                    mutable = self.at("MUT")
                    if mutable:
                        self.eat()
                    name = self.expect("IDENT")
                    self.expect("@")
                    items.append(A.PatIdent(name.text, span=_span(begin, name),
                                            is_ref=by_ref, is_mut=mutable))
                else:
                    items.append(A.PatWild(span=_span(begin)))
                self.expect("..")
            else:
                items.append(self.parse_pattern())
            if not self.at(","):
                break
            self.eat(",")
        end = self.expect("]")
        return A.PatSlice(items, span=_span(start, end), rest_index=rest)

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
        if name in ("cfg", "env", "option_env", "line", "column", "file"):
            config = self.config or BuildConfig()
            self.expect("(")
            if name == "cfg":
                value = config.matches(self._cfg_predicate())
                expr = A.BoolLit(value, span=_span(start))
            elif name in ("env", "option_env"):
                key = self._string_argument()
                value = config.metadata(key)
                if name == "env":
                    message = None
                    if self.at(",") and self.peek(1).kind != ")":
                        self.eat()
                        message = self._string_argument()
                    if value is None:
                        self.error(message or f"environment variable `{key}` not defined at compile time", start)
                    expr = A.StrLit(value, span=_span(start))
                else:
                    variant = "Some" if value is not None else "None"
                    expr = A.Path(["Option", variant], _span(start), owner_args=["&str"])
                    if value is not None:
                        expr = A.Call(expr, [A.StrLit(value, span=_span(start))], _span(start))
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
            if self.at(","):
                self.eat()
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
