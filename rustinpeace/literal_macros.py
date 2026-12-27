"""Built-in macros that reduce to literals during parsing."""
from . import ast_nodes as A
from .diagnostics import CompileError


def stringify(tokens):
    """Retain token spellings, collapsing whitespace between input tokens."""
    pieces = []
    previous = None
    for token in tokens:
        if previous and (previous.end_line, previous.end_col) != (token.line, token.col):
            pieces.append(" ")
        raw = (token.kind == "IDENT" and token.end_col - token.col == len(token.text) + 2)
        pieces.append(("r#" if raw else "") + token.text)
        previous = token
    return "".join(pieces)


def concat_piece(expr, tokens):
    sign = ""
    if isinstance(expr, A.Unary) and expr.op == "-":
        expr = expr.expr
        if not isinstance(expr, (A.IntLit, A.FloatLit)):
            raise CompileError("expected a literal", span=expr.span)
        sign = "-"
    if isinstance(expr, A.ByteStrLit) or tokens[0].kind == "BYTE":
        raise CompileError("cannot concatenate a byte string literal", span=expr.span)
    if isinstance(expr, (A.StrLit, A.CharLit)):
        return expr.value
    if isinstance(expr, A.BoolLit):
        return "true" if expr.value else "false"
    if isinstance(expr, A.IntLit):
        return sign + str(expr.value)
    if isinstance(expr, A.FloatLit):
        # Rust preserves the lexical precision and exponent of float literals.
        spelling = next(t.text for t in tokens if t.kind == "FLOAT")
        return sign + spelling.removesuffix(expr.suffix or "").replace("_", "")
    raise CompileError("expected a literal", span=expr.span)


def parse_literal(parser, name, start):
    if name == "stringify":
        _, tokens, _ = parser._read_balanced_delim()
        return A.StrLit(stringify(tokens), span=start.span)
    parser.expect("(")
    if name == "concat":
        words = []
        while not parser.at(")"):
            index = parser.i
            expr = parser.parse_expr()
            words.append(concat_piece(expr, parser.toks[index:parser.i]))
            if not parser.at(","):
                break
            parser.eat(",")
        parser.expect(")")
        return A.StrLit("".join(words), span=start.span)

    path = parser._string_argument()
    if parser.at(","):
        parser.eat(",")
    parser.expect(")")
    if parser.read_asset is None:
        raise CompileError(f"`{name}!` needs a source file", span=start.span,
                           help="use check_file or compile_file to load embedded resources")
    data = parser.read_asset(path, start.span)
    if name == "include_bytes":
        return A.ByteStrLit(data, span=start.span)
    try:
        # Decode bytes directly to preserve a BOM and every CRLF.
        return A.StrLit(data.decode("utf-8"), span=start.span)
    except UnicodeDecodeError as exc:
        raise CompileError(f"`{path}` wasn't a UTF-8 file", span=start.span,
                           note=f"invalid UTF-8 at byte {exc.start}") from exc
