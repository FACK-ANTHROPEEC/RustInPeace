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
         "+=", "-=", "*=", "/=", "%="]
SINGLE = set("(){}[],;:+-*/%=<>!&.|?@#")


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


def lex(src: str, filename: str = ""):
    toks = []

    def sp(sl, sc, el, ec):
        return Span(sl, sc, el, ec, filename)
    i = 0
    n = len(src)
    line = 1
    col = 1

    def advance(k=1):
        nonlocal i, line, col
        for _ in range(k):
            if i < n and src[i] == "\n":
                line += 1
                col = 1
            else:
                col += 1
            i += 1

    def add(kind, text, value, sl, sc, el, ec):
        toks.append(Token(kind, text, value, sl, sc, el, ec, filename))

    while i < n:
        c = src[i]
        # whitespace
        if c in " \t\r\n":
            advance()
            continue
        # comments
        if c == "/" and i + 1 < n and src[i + 1] == "/":
            while i < n and src[i] != "\n":
                advance()
            continue
        if c == "/" and i + 1 < n and src[i + 1] == "*":
            sl, sc = line, col
            advance(2)
            closed = False
            while i < n:
                if src[i] == "*" and i + 1 < n and src[i + 1] == "/":
                    advance(2)
                    closed = True
                    break
                advance()
            if not closed:
                raise CompileError("unterminated block comment",
                                   span=sp(sl, sc, sl, sc + 2))
            continue

        sl, sc = line, col

        # string literal
        if c == '"':
            advance()
            buf = []
            closed = False
            while i < n:
                ch = src[i]
                if ch == '"':
                    advance()
                    closed = True
                    break
                if ch == "\\":
                    if i + 1 >= n:
                        break
                    esc = src[i + 1]
                    mapping = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\",
                               '"': '"', "0": "\0", "'": "'"}
                    if esc not in mapping:
                        raise CompileError(
                            f"unknown escape sequence: `\\{esc}`",
                            span=sp(line, col, line, col + 2))
                    buf.append(mapping[esc])
                    advance(2)
                    continue
                buf.append(ch)
                advance()
            if not closed:
                raise CompileError("unterminated string literal",
                                   span=sp(sl, sc, sl, sc + 1))
            add("STR", src_slice(src, i, sl, sc), "".join(buf), sl, sc, line, col)
            continue

        # char literal
        if c == "'":
            # A lifetime (`'a`, `'static`, `'_`) is an apostrophe + identifier
            # that is not closed by a matching quote.  Lifetimes are parsed and
            # then erased by the checker/codegen (this compiler has no lifetime
            # checking).
            if i + 1 < n and (src[i + 1].isalpha() or src[i + 1] == "_"):
                j = i + 1
                while j < n and (src[j].isalnum() or src[j] == "_"):
                    j += 1
                if not (j < n and src[j] == "'"):
                    text = src[i:j]
                    advance(j - i)
                    add("LIFETIME", text, text[1:], sl, sc, line, col)
                    continue
            advance()
            if i >= n:
                raise CompileError("unterminated character literal",
                                   span=sp(sl, sc, sl, sc + 1))
            ch = src[i]
            if ch == "\\":
                if i + 1 >= n:
                    raise CompileError("unterminated character literal",
                                       span=sp(sl, sc, sl, sc + 1))
                esc = src[i + 1]
                mapping = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\",
                           "'": "'", '"': '"', "0": "\0"}
                if esc not in mapping:
                    raise CompileError(
                        f"unknown character escape: `\\{esc}`",
                        span=sp(line, col, line, col + 2))
                val = mapping[esc]
                advance(2)
            elif ch == "'":
                raise CompileError("empty character literal",
                                   span=sp(sl, sc, sl, sc + 2))
            else:
                val = ch
                advance()
            if i >= n or src[i] != "'":
                raise CompileError(
                    "character literal may only contain one codepoint",
                    span=sp(sl, sc, line, col))
            advance()
            add("CHAR", "'" + val + "'", val, sl, sc, line, col)
            continue

        # number
        if c.isdigit():
            j = i
            while j < n and (src[j].isdigit() or src[j] == "_"):
                j += 1
            is_float = False
            if (j < n and src[j] == "."
                    and not (j + 1 < n and (src[j + 1] in "._"
                                            or src[j + 1].isalpha()))):
                # `0.` / `1.` are floats in Rust; `1..2` stays an int + range
                is_float = True
                j += 1
                while j < n and (src[j].isdigit() or src[j] == "_"):
                    j += 1
            if j < n and src[j] in "eE":
                # exponent
                k = j + 1
                if k < n and src[k] in "+-":
                    k += 1
                if k < n and src[k].isdigit():
                    is_float = True
                    j = k
                    while j < n and src[j].isdigit():
                        j += 1
            if j < n and src[j].isalpha():
                # numeric literal suffix such as `0usize`, `1u8`, `2.5f64`.
                k = j
                while k < n and (src[k].isalnum() or src[k] == "_"):
                    k += 1
                suffix = src[j:k]
                if suffix in ("u8", "u16", "u32", "u64", "u128", "usize",
                              "i8", "i16", "i32", "i64", "i128", "isize"):
                    j = k
                elif suffix in ("f32", "f64"):
                    is_float = True
                    j = k
            text = src[i:j]
            clean = text.replace("_", "")
            for suf in ("usize", "isize", "u128", "i128", "u64", "i64", "u32",
                        "i32", "u16", "i16", "u8", "i8", "f32", "f64"):
                if clean.endswith(suf):
                    clean = clean[:-len(suf)]
                    break
            k = j - i
            advance(k)
            if is_float:
                add("FLOAT", text, float(clean), sl, sc, line, col)
            else:
                add("INT", text, int(clean), sl, sc, line, col)
            continue

        # identifier / keyword
        if c.isalpha() or c == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            word = src[i:j]
            advance(j - i)
            kind = KEYWORDS.get(word, "IDENT")
            add(kind, word, word if kind == "IDENT" else None, sl, sc, line, col)
            continue

        # multi-char operators
        matched = False
        for op in MULTI:
            if src.startswith(op, i):
                advance(len(op))
                add(op, op, op, sl, sc, line, col)
                matched = True
                break
        if matched:
            continue

        if c == "$":
            advance()
            add("DOLLAR", "$", "$", sl, sc, line, col)
            continue

        if c in SINGLE:
            advance()
            add(c, c, c, sl, sc, line, col)
            continue

        raise CompileError(f"unknown start of token: `{c}`",
                           span=sp(sl, sc, sl, sc + 1))

    add("EOF", "", None, line, col, line, col)
    return toks


def src_slice(src, end, sl, sc):
    # placeholder text for string tokens; parser only uses .value
    return '"'
