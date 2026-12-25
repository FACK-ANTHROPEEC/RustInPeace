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
_ALL_SUFFIXES = (
    "usize", "isize", "u128", "i128", "u64", "i64", "u32",
    "i32", "u16", "i16", "u8", "i8", "f32", "f64",
)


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
        self.src = src
        self.n = len(src)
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
            while self.i < n:
                if src[self.i] == "*" and self.i + 1 < n and src[self.i + 1] == "/":
                    self._advance(2)
                    return True
                self._advance()
            raise CompileError("unterminated block comment",
                               span=self._span(sl, sc, sl, sc + 2))
        return False

    def _lex_escape(self, error_prefix: str) -> str:
        esc = self.src[self.i + 1]
        if esc not in _ESCAPES:
            raise CompileError(
                f"{error_prefix}: `\\{esc}`",
                span=self._span(self.line, self.col, self.line, self.col + 2))
        self._advance(2)
        return _ESCAPES[esc]

    def _lex_string(self, sl, sc):
        src, n = self.src, self.n
        self._advance()
        buf = []
        closed = False
        while self.i < n:
            ch = src[self.i]
            if ch == '"':
                self._advance()
                closed = True
                break
            if ch == "\\":
                if self.i + 1 >= n:
                    break
                buf.append(self._lex_escape("unknown escape sequence"))
                continue
            buf.append(ch)
            self._advance()
        if not closed:
            raise CompileError("unterminated string literal",
                               span=self._span(sl, sc, sl, sc + 1))
        self._emit("STR", src_slice(src, self.i, sl, sc), "".join(buf), sl, sc)

    def _lex_char_or_lifetime(self, sl, sc):
        src, n, i = self.src, self.n, self.i
        # A lifetime (`'a`, `'static`, `'_`) is an apostrophe + identifier
        # not closed by a matching quote. Lifetimes are erased after parsing.
        if i + 1 < n and (src[i + 1].isalpha() or src[i + 1] == "_"):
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
            val = self._lex_escape("unknown character escape")
        elif ch == "'":
            raise CompileError("empty character literal",
                               span=self._span(sl, sc, sl, sc + 2))
        else:
            val = ch
            self._advance()
        if self.i >= n or src[self.i] != "'":
            raise CompileError(
                "character literal may only contain one codepoint",
                span=self._span(sl, sc, self.line, self.col))
        self._advance()
        self._emit("CHAR", "'" + val + "'", val, sl, sc)

    def _lex_number(self, sl, sc):
        src, n, j = self.src, self.n, self.i
        if (j + 1 < n and src[j] == "0" and src[j + 1] in "xXoObB"):
            base = {"x": 16, "o": 8, "b": 2, "X": 16, "O": 8, "B": 2}[src[j + 1]]
            digits = "0123456789abcdefABCDEF" if base == 16 else (
                "01234567" if base == 8 else "01")
            k = j + 2
            while k < n and (src[k] in digits or src[k] == "_"):
                k += 1
            end = k
            if k < n and src[k].isalpha():
                while k < n and (src[k].isalnum() or src[k] == "_"):
                    k += 1
                suf = src[end:k]
                if suf in _INT_SUFFIXES or suf in _FLOAT_SUFFIXES:
                    end = k
            text = src[j:end]
            clean = text.replace("_", "")
            for suf in _ALL_SUFFIXES:
                if clean.endswith(suf):
                    clean = clean[:-len(suf)]
                    break
            self._advance(end - j)
            self._emit("INT", text, int(clean[2:], base), sl, sc)
            return
        while j < n and (src[j].isdigit() or src[j] == "_"):
            j += 1
        is_float = False
        # `0.` / `1.` are floats in Rust; `1..2` stays an int + range
        if (j < n and src[j] == "."
                and not (j + 1 < n and (src[j + 1] in "._" or src[j + 1].isalpha()))):
            is_float = True
            j += 1
            while j < n and (src[j].isdigit() or src[j] == "_"):
                j += 1
        if j < n and src[j] in "eE":
            k = j + 1
            if k < n and src[k] in "+-":
                k += 1
            if k < n and src[k].isdigit():
                is_float = True
                j = k
                while j < n and src[j].isdigit():
                    j += 1
        if j < n and src[j].isalpha():
            k = j
            while k < n and (src[k].isalnum() or src[k] == "_"):
                k += 1
            suffix = src[j:k]
            if suffix in _INT_SUFFIXES:
                j = k
            elif suffix in _FLOAT_SUFFIXES:
                is_float = True
                j = k
        text = src[self.i:j]
        clean = text.replace("_", "")
        for suf in _ALL_SUFFIXES:
            if clean.endswith(suf):
                clean = clean[:-len(suf)]
                break
        self._advance(j - self.i)
        if is_float:
            self._emit("FLOAT", text, float(clean), sl, sc)
        else:
            self._emit("INT", text, int(clean), sl, sc)

    def _lex_ident(self, sl, sc):
        src, n, j = self.src, self.n, self.i
        while j < n and (src[j].isalnum() or src[j] == "_"):
            j += 1
        word = src[self.i:j]
        self._advance(j - self.i)
        kind = KEYWORDS.get(word, "IDENT")
        self._emit(kind, word, word if kind == "IDENT" else None, sl, sc)

    def _lex_operator(self, sl, sc):
        src, i = self.src, self.i
        for op in MULTI:
            if src.startswith(op, i):
                self._advance(len(op))
                self._emit(op, op, op, sl, sc)
                return
        c = src[i]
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
            elif c.isdigit():
                self._lex_number(sl, sc)
            elif c.isalpha() or c == "_":
                self._lex_ident(sl, sc)
            else:
                self._lex_operator(sl, sc)
        self._emit("EOF", "", None, self.line, self.col)
        return self.toks


def lex(src: str, filename: str = ""):
    return _Scanner(src, filename).scan()


def src_slice(src, end, sl, sc):
    # placeholder text for string tokens; parser only uses .value
    return '"'
