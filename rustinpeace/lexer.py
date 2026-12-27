"""Hand-written lexer for the rustinpeace Rust subset.

Tokens carry line/column spans (1-based) so diagnostics can underline things.
"""
from dataclasses import dataclass

from .diagnostics import CompileError
from .ast_nodes import Span


KEYWORDS = {
    "let": "LET",
    "mut": "MUT",
    "fn": "FN",
    "if": "IF",
    "else": "ELSE",
    "while": "WHILE",
    "loop": "LOOP",
    "for": "FOR",
    "in": "IN",
    "return": "RETURN",
    "break": "BREAK",
    "continue": "CONTINUE",
    "struct": "STRUCT",
    "enum": "ENUM",
    "impl": "IMPL",
    "match": "MATCH",
    "unsafe": "UNSAFE",
    "as": "AS",
    "true": "TRUE",
    "false": "FALSE",
    "self": "SELF",
    "Self": "SELFTYPE",
    "pub": "PUB",
    "use": "USE",
    "mod": "MOD",
    "trait": "TRAIT",
    "const": "CONST",
    "static": "STATIC",
    "extern": "EXTERN",
    "crate": "CRATE",
}

# longest first
MULTI = ["..=", "->", "=>", "::", "..", "==", "!=", "<=", ">=", "&&", "||",
         "+=", "-=", "*=", "/=", "%=", "<<=", "<<", "&=", "|=", "^="]
_MULTI_BY_FIRST = {c: tuple(op for op in MULTI if op[0] == c) for c in {op[0] for op in MULTI}}
SINGLE = set("(){}[],;:+-*/%=<>!&.|?@#^")

_ESCAPES = {
    "n": "\n", "t": "\t", "r": "\r", "\\": "\\",
    '"': '"', "0": "\0", "'": "'",
}
_INT_SUFFIXES = (
    "u8", "u16", "u32", "u64", "u128", "usize",
    "i8", "i16", "i32", "i64", "i128", "isize",
)
_FLOAT_SUFFIXES = ("f32", "f64")
_HEX = frozenset("0123456789abcdefABCDEF")
_RADIX = {"0x": 16, "0o": 8, "0b": 2}


@dataclass
class Token:
    kind: str
    text: str
    value: object
    line: int
    col: int
    end_line: int
    end_col: int
    file: str = ""

    @property
    def span(self):
        return Span(self.line, self.col, self.end_line, self.end_col, self.file)


class _Scanner:
    def __init__(self, src: str, filename: str = ""):
        self.src = src.removeprefix("\ufeff").replace("\r\n", "\n")
        self.n = len(self.src)
        self.filename = filename
        self.i = 0
        self.line = 1
        self.col = 1
        self.toks = []

    def _span(self, sl, sc, el, ec):
        return Span(sl, sc, el, ec, self.filename)

    def _advance(self, k=1):
        src, n = self.src, self.n
        for _ in range(k):
            if self.i < n and src[self.i] == "\n":
                self.line += 1
                self.col = 1
            else:
                self.col += 1
            self.i += 1

    def _emit(self, kind, text, value, sl, sc):
        self.toks.append(
            Token(kind, text, value, sl, sc, self.line, self.col, self.filename)
        )

    def _skip_trivia(self) -> bool:
        src, n, i = self.src, self.n, self.i
        c = src[i]
        if c in " \t\r\n":
            self._advance()
            return True
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while self.i < n and src[self.i] != "\n":
                self._advance()
            return True
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            sl, sc = self.line, self.col
            self._advance(2)
            depth = 1
            while self.i < n:
                if src.startswith("/*", self.i):
                    depth += 1
                    self._advance(2)
                elif src.startswith("*/", self.i):
                    depth -= 1
                    self._advance(2)
                    if depth == 0:
                        return True
                else:
                    self._advance()
            raise CompileError("unterminated block comment", code="E0758",
                               span=self._span(sl, sc, sl, sc + 2))
        return False

    def _lex_escape(self, error_prefix: str, *, continuation=False, byte=False) -> str:
        src, i = self.src, self.i
        esc = src[i + 1]

        def error(msg, length=2):
            raise CompileError(msg, span=self._span(self.line, self.col, self.line, self.col + length))

        if esc in _ESCAPES:
            self._advance(2)
            return _ESCAPES[esc]
        if continuation and esc == "\n":
            self._advance(2)
            while self.i < self.n and src[self.i] in " \t\n\r":
                self._advance()
            return ""
        if esc == "x":
            pair = src[i + 2:i + 4]
            if len(pair) != 2 or any(ch not in _HEX for ch in pair):
                error("invalid character in numeric character escape", 2 + len(pair))
            value = int(pair, 16)
            if not byte and value > 127:
                error("out of range hex escape", 4)
            self._advance(4)
            return chr(value)
        if esc == "u":
            if byte:
                error("unicode escape in byte literal")
            if not src.startswith("{", i + 2):
                error("incorrect unicode escape sequence")
            j = i + 3
            if src.startswith("_", j):
                error("invalid start of unicode escape: `_`", 4)
            digits = []
            while j < self.n and src[j] != "}":
                if src[j] in _HEX:
                    digits.append(src[j])
                    if len(digits) > 6:
                        error("overlong unicode escape", j - i + 1)
                elif src[j] != "_":
                    error("invalid character in unicode escape", j - i + 1)
                j += 1
            if j >= self.n:
                error("unterminated unicode escape", j - i)
            if not digits:
                error("empty unicode escape", j - i + 1)
            value = int("".join(digits), 16)
            if value > 0x10ffff or 0xd800 <= value <= 0xdfff:
                error("invalid unicode character escape", j - i + 1)
            self._advance(j - i + 1)
            return chr(value)
        error(f"{error_prefix}: `\\{esc}`")

    def _lex_raw(self, sl, sc, *, byte=False):
        """Read r"...", r##"..."## or a raw identifier like r#type."""
        src, start = self.src, self.i
        j = start + 1
        while j < self.n and src[j] == "#":
            j += 1
        hashes = j - start - 1
        if j >= self.n or src[j] != '"':
            if not byte and hashes == 1 and j < self.n and (src[j].isalpha() or src[j] == "_"):
                end = j + 1
                while end < self.n and (src[end].isalnum() or src[end] == "_"):
                    end += 1
                ident = src[j:end]
                if ident in ("_", "self", "Self", "super", "crate"):
                    raise CompileError(f"`{ident}` cannot be a raw identifier",
                                       span=self._span(sl, sc, sl, sc + end - start))
                self._advance(end - start)
                self._emit("IDENT", ident, ident, sl, sc)
                return
            raise CompileError("invalid raw string delimiter", span=self._span(sl, sc, sl, sc + 2))
        if hashes > 255:
            raise CompileError("too many `#` symbols: raw strings may be delimited by up to 255 `#` symbols",
                               span=self._span(sl, sc, sl, sc + hashes + 1))
        terminator = '"' + "#" * hashes
        end = src.find(terminator, j + 1)
        if end < 0:
            raise CompileError("unterminated raw string", code="E0748",
                               span=self._span(sl, sc, sl, sc + hashes + 2),
                               help=f"end the string with `{terminator}`")
        self._advance(end + len(terminator) - start)
        contents = src[j + 1:end]
        if byte and not contents.isascii():
            raise CompileError("non-ASCII character in raw byte string literal",
                               span=self._span(sl, sc, self.line, self.col))
        self._emit_string(start, contents, sl, sc, byte)

    def _emit_string(self, start, contents, sl, sc, byte):
        if byte:
            self._emit("BYTE_STR", self.src[start-1:self.i], contents.encode("latin-1"), sl, sc)
        else:
            self._emit("STR", self.src[start:self.i], contents, sl, sc)

    def _lex_string(self, sl, sc, *, byte=False):
        src, n, start = self.src, self.n, self.i
        self._advance()
        buf = []
        while self.i < n:
            ch = src[self.i]
            if ch == '"':
                self._advance()
                self._emit_string(start, "".join(buf), sl, sc, byte)
                return
            if ch == "\\":
                if self.i + 1 >= n:
                    break
                buf.append(self._lex_escape("unknown escape sequence", continuation=True, byte=byte))
                continue
            if byte and not ch.isascii():
                raise CompileError("non-ASCII character in byte string literal",
                                   span=self._span(self.line, self.col, self.line, self.col+1))
            buf.append(ch)
            self._advance()
        raise CompileError("unterminated string literal", code="E0765",
                           span=self._span(sl, sc, sl, sc + 1))

    def _lex_char_or_lifetime(self, sl, sc, *, byte=False):
        src, n, i = self.src, self.n, self.i
        # A lifetime (`'a`, `'static`, `'_`) is an apostrophe + identifier
        # not closed by a matching quote.
        if not byte and i + 1 < n and (src[i + 1].isalpha() or src[i + 1] == "_"):
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            if not (j < n and src[j] == "'"):
                text = src[i:j]
                self._advance(j - i)
                self._emit("LIFETIME", text, text[1:], sl, sc)
                return
        self._advance()
        if self.i >= n:
            raise CompileError("unterminated character literal",
                               span=self._span(sl, sc, sl, sc + 1))
        ch = src[self.i]
        if ch == "\\":
            if self.i + 1 >= n:
                raise CompileError("unterminated character literal",
                                   span=self._span(sl, sc, sl, sc + 1))
            val = self._lex_escape("unknown character escape", byte=byte)
        elif ch == "'":
            raise CompileError("empty character literal",
                               span=self._span(sl, sc, sl, sc + 2))
        else:
            if byte and not ch.isascii():
                raise CompileError("non-ASCII character in byte literal",
                                   span=self._span(sl, sc, sl, sc+3))
            val = ch
            self._advance()
        if self.i >= n or src[self.i] != "'":
            raise CompileError(
                "character literal may only contain one codepoint",
                span=self._span(sl, sc, self.line, self.col))
        self._advance()
        if byte:
            self._emit("BYTE", src[i-1:self.i], ord(val), sl, sc)
        else:
            self._emit("CHAR", src[i:self.i], val, sl, sc)

    def _lex_number(self, sl, sc):
        src, n, start = self.src, self.n, self.i
        j = start
        radix = _RADIX.get(src[j:j + 2], 10)
        if radix != 10:
            j += 2
        body = j
        valid = _HEX if radix == 16 else "0123456789"
        while j < n and (src[j] in valid or src[j] == "_"):
            if radix < 10 and src[j] != "_" and int(src[j]) >= radix:
                col = sc + j - start
                raise CompileError(f"invalid digit for a base {radix} literal",
                                   span=self._span(sl, col, sl, col + 1))
            j += 1
        if not src[body:j].strip("_"):
            raise CompileError("no valid digits found for number", code="E0768",
                               span=self._span(sl, sc, sl, sc + j - start))
        floating = False
        # The dots in p.1.0, 1..2, and 1.foo() are not decimal points.
        if radix == 10 and not (self.toks and self.toks[-1].kind == "."):
            if (j < n and src[j] == "." and not (
                    j + 1 < n and (src[j + 1] in "._" or src[j + 1].isalpha()))):
                floating = True
                j += 1
                while j < n and src[j] in "0123456789_":
                    j += 1
            if j < n and src[j] in "eE":
                floating = True
                j += 1
                if j < n and src[j] in "+-":
                    j += 1
                exponent = j
                while j < n and src[j] in "0123456789_":
                    j += 1
                if not src[exponent:j].strip("_"):
                    raise CompileError("expected at least one digit in exponent",
                                       span=self._span(sl, sc, sl, sc + j - start))

        # First find the boundary. Searching the whole literal for a suffix
        # would incorrectly strip the last three digits of hex 0xf32.
        end = j
        while end < n and (src[end].isalnum() or src[end] == "_"):
            end += 1
        suffix = src[j:end]
        if suffix:
            if suffix in _FLOAT_SUFFIXES and radix == 10:
                floating = True
            elif floating or suffix not in _INT_SUFFIXES:
                what = "float" if floating else "number"
                raise CompileError(f"invalid suffix `{suffix}` for {what} literal",
                                   span=self._span(sl, sc + j - start, sl, sc + end - start))
        text = src[start:end]
        clean = src[body:j].replace("_", "")
        self._advance(end - start)
        if floating:
            self._emit("FLOAT", text, float(clean), sl, sc)
        else:
            digits = clean.lstrip("0") or "0"
            if len(digits) > 128 or (value := int(digits, radix)) >= 1 << 128:
                raise CompileError("integer literal is too large", span=self._span(sl, sc, sl, self.col),
                                   note="integer literals must fit in a u128")
            self._emit("INT", text, value, sl, sc)

    def _lex_ident(self, sl, sc):
        src, n, j = self.src, self.n, self.i
        while j < n and (src[j].isalnum() or src[j] == "_"):
            j += 1
        word = src[self.i:j]
        # The scan above cannot cross a line boundary.
        self.col += j - self.i
        self.i = j
        kind = KEYWORDS.get(word, "IDENT")
        self._emit(kind, word, word if kind == "IDENT" else None, sl, sc)

    def _lex_operator(self, sl, sc):
        src, i = self.src, self.i
        c = src[i]
        for op in _MULTI_BY_FIRST.get(c, ()):
            if src.startswith(op, i):
                self._advance(len(op))
                self._emit(op, op, op, sl, sc)
                return
        if c == "$":
            self._advance()
            self._emit("DOLLAR", "$", "$", sl, sc)
            return
        if c in SINGLE:
            self._advance()
            self._emit(c, c, c, sl, sc)
            return
        raise CompileError(f"unknown start of token: `{c}`",
                           span=self._span(sl, sc, sl, sc + 1))

    def scan(self):
        src, n = self.src, self.n
        while self.i < n:
            if self._skip_trivia():
                continue
            sl, sc = self.line, self.col
            c = src[self.i]
            if c == '"':
                self._lex_string(sl, sc)
            elif c == "'":
                self._lex_char_or_lifetime(sl, sc)
            elif c == "b" and self.i + 1 < n and src[self.i+1] in ("'", '"'):
                self._advance()
                if src[self.i] == "'":
                    self._lex_char_or_lifetime(sl, sc, byte=True)
                else:
                    self._lex_string(sl, sc, byte=True)
            elif src.startswith("br", self.i) and self.i + 2 < n and src[self.i+2] in ("#", '"'):
                self._advance()
                self._lex_raw(sl, sc, byte=True)
            elif c in "0123456789":
                self._lex_number(sl, sc)
            elif c == "r" and self.i + 1 < n and src[self.i + 1] in ('#', '"'):
                self._lex_raw(sl, sc)
            elif c.isalpha() or c == "_":
                self._lex_ident(sl, sc)
            else:
                self._lex_operator(sl, sc)
        self._emit("EOF", "", None, self.line, self.col)
        return self.toks


def lex(src: str, filename: str = ""):
    return _Scanner(src, filename).scan()
