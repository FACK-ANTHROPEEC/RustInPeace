"""Pure-stdlib declarative `macro_rules!` pattern matcher and token transcriber.

Operates directly on `lexer.Token` streams and `ast_nodes.MacroRules` nodes:
- Fragment specifiers: `expr`, `ident`, `ty`, `literal`, `stmt`, `block`, `pat`, `tt`
- Repetitions: `$( ... )*`, `$( ... )+`, `$( ... )?` with optional separator token
- Multi-arm dispatch (first matching arm wins)
- Nested delimiters (`()`, `[]`, `{}`) and recursive macro expansion with depth limit
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple, Union

from . import ast_nodes as A
from .diagnostics import CompileError
from .lexer import Token

_PAIRS = {"(": ")", "[": "]", "{": "}"}
_CLOSERS = {")", "]", "}"}
_VALID_SPECS = {"expr", "ident", "ty", "literal", "stmt", "block", "pat", "tt"}
_LITERAL_KINDS = {"INT", "FLOAT", "STR", "CHAR", "BYTE", "BYTE_STR", "TRUE", "FALSE"}


# ----------------------------------------------------------------- pattern IR

@dataclass(frozen=True)
class _Lit:
    kind: str
    text: str


@dataclass(frozen=True)
class _Group:
    open_kind: str
    close_kind: str
    items: Tuple["_PatItem", ...]


@dataclass(frozen=True)
class _Frag:
    name: str
    spec: str


@dataclass(frozen=True)
class _Rep:
    items: Tuple["_PatItem", ...]
    sep: Optional[Tuple[str, str]]  # (kind, text)
    op: str  # "*", "+", or "?"


_PatItem = Union[_Lit, _Group, _Frag, _Rep]


@dataclass
class _TokVal:
    tokens: List[Token]


@dataclass
class _RepVal:
    iters: List[Dict[str, "_BindVal"]]


_BindVal = Union[_TokVal, _RepVal]


# ------------------------------------------------------------- token helpers

def _read_group(tokens: Sequence[Token], idx: int) -> Tuple[List[Token], int]:
    """Read a balanced delimiter group starting at `idx`.

    Returns `(inner_tokens, next_index_after_close)`.
    """
    open_tok = tokens[idx]
    close_kind = _PAIRS[open_tok.kind]
    stack = [close_kind]
    i = idx + 1
    while i < len(tokens):
        t = tokens[i]
        if t.kind in _PAIRS:
            stack.append(_PAIRS[t.kind])
        elif t.kind == stack[-1]:
            stack.pop()
            if not stack:
                return list(tokens[idx + 1:i]), i + 1
        elif t.kind in _CLOSERS:
            raise CompileError(
                f"unexpected closing delimiter `{t.text}`, expected `{stack[-1]}`",
                span=t.span,
            )
        i += 1
    raise CompileError(f"unclosed delimiter `{open_tok.text}`", span=open_tok.span)


def _match_token(tok: Token, kind: str, text: str) -> bool:
    return tok.kind == kind and tok.text == text


def _clone_token(tok: Token, span: Optional[A.Span] = None) -> Token:
    if span is None:
        return tok
    return Token(
        tok.kind, tok.text, tok.value,
        span.line, span.col, span.end_line, span.end_col, span.file,
    )


# ------------------------------------------------------------ pattern parser

def _parse_pattern(tokens: Sequence[Token]) -> Tuple[_PatItem, ...]:
    items: List[_PatItem] = []
    i = 0
    n = len(tokens)
    while i < n:
        t = tokens[i]
        if t.kind == "DOLLAR":
            if i + 1 >= n:
                raise CompileError("unexpected end of macro pattern after `$`", span=t.span)
            nxt = tokens[i + 1]
            if nxt.kind == "(":
                inner, after = _read_group(tokens, i + 1)
                if after >= n:
                    raise CompileError("expected `*`, `+`, or `?` after repetition pattern", span=t.span)
                sep: Optional[Tuple[str, str]] = None
                if tokens[after].text in ("*", "+", "?"):
                    op = tokens[after].text
                    i = after + 1
                else:
                    if after + 1 >= n or tokens[after + 1].text not in ("*", "+", "?"):
                        raise CompileError(
                            f"expected repetition operator (`*`, `+`, `?`), found `{tokens[after].text}`",
                            span=tokens[after].span,
                        )
                    sep = (tokens[after].kind, tokens[after].text)
                    op = tokens[after + 1].text
                    i = after + 2
                if op == "?" and sep is not None:
                    raise CompileError(
                        "the `?` macro repetition operator does not take a separator",
                        span=tokens[after].span,
                    )
                items.append(_Rep(_parse_pattern(inner), sep, op))
                continue
            if nxt.kind == "IDENT":
                if i + 3 >= n or tokens[i + 2].kind != ":" or tokens[i + 3].kind != "IDENT":
                    raise CompileError(
                        f"expected fragment specifier after `${nxt.text}:`",
                        span=nxt.span,
                    )
                spec = tokens[i + 3].text
                if spec not in _VALID_SPECS:
                    raise CompileError(
                        f"invalid fragment specifier `{spec}`",
                        span=tokens[i + 3].span,
                    )
                items.append(_Frag(nxt.text, spec))
                i += 4
                continue
            # Escaped literal `$`
            items.append(_Lit(nxt.kind, nxt.text))
            i += 2
            continue
        if t.kind in _PAIRS:
            inner, after = _read_group(tokens, i)
            items.append(_Group(t.kind, _PAIRS[t.kind], _parse_pattern(inner)))
            i = after
            continue
        items.append(_Lit(t.kind, t.text))
        i += 1
    return tuple(items)


# ---------------------------------------------------------- fragment matcher

def _next_boundary(rest: Sequence[_PatItem]) -> Optional[Tuple[str, str]]:
    if not rest:
        return None
    head = rest[0]
    if isinstance(head, _Lit):
        return (head.kind, head.text)
    if isinstance(head, _Group):
        return (head.open_kind, head.open_kind)
    return None


def _capture_fragment(
    spec: str,
    tokens: Sequence[Token],
    pos: int,
    stop_at: Optional[Tuple[str, str]] = None,
) -> Optional[Tuple[List[Token], int]]:
    """Return `(captured_tokens, next_pos)` or `None` if fragment doesn't match."""
    n = len(tokens)
    if pos >= n:
        return None
    t = tokens[pos]

    if spec == "ident":
        if t.kind == "IDENT":
            return [t], pos + 1
        return None

    if spec == "literal":
        if t.kind in _LITERAL_KINDS:
            return [t], pos + 1
        if t.kind == "-" and pos + 1 < n and tokens[pos + 1].kind in ("INT", "FLOAT"):
            return [t, tokens[pos + 1]], pos + 2
        return None

    if spec == "block":
        if t.kind != "{":
            return None
        try:
            _inner, after = _read_group(tokens, pos)
        except CompileError:
            return None
        return list(tokens[pos:after]), after

    if spec == "tt":
        if t.kind in _PAIRS:
            try:
                _inner, after = _read_group(tokens, pos)
            except CompileError:
                return None
            return list(tokens[pos:after]), after
        if t.kind in _CLOSERS:
            return None
        return [t], pos + 1

    # Balanced multi-token fragments: expr, ty, stmt, pat
    default_stops = {
        "expr": {",", ";", ")", "]", "}"},
        "ty": {",", ";", "=", ")", "]", "}", "{"},
        "stmt": {";", "}"},
        "pat": {",", ";", "=", "=>", ")", "]", "}"},
    }[spec]

    i = pos
    depth = 0
    angle_depth = 0
    while i < n:
        cur = tokens[i]
        if depth == 0 and (spec != "ty" or angle_depth == 0):
            if stop_at is not None and i > pos and _match_token(cur, stop_at[0], stop_at[1]):
                break
            if cur.kind in default_stops or cur.text in default_stops:
                if spec == "stmt" and cur.kind == ";":
                    i += 1
                    break
                if i == pos:
                    return None
                break
        if cur.kind in _PAIRS:
            depth += 1
        elif cur.kind in _CLOSERS:
            if depth == 0:
                if i == pos:
                    return None
                break
            depth -= 1
        elif spec == "ty" and depth == 0:
            if cur.kind == "<":
                angle_depth += 1
            elif cur.kind == ">" and angle_depth > 0:
                angle_depth -= 1
        i += 1

    if i == pos:
        return None
    return list(tokens[pos:i]), i


# ----------------------------------------------------------- pattern matcher

def _collect_pattern_vars(items: Sequence[_PatItem]) -> List[str]:
    names: List[str] = []
    for it in items:
        if isinstance(it, _Frag):
            if it.name not in names:
                names.append(it.name)
        elif isinstance(it, _Group):
            for nm in _collect_pattern_vars(it.items):
                if nm not in names:
                    names.append(nm)
        elif isinstance(it, _Rep):
            for nm in _collect_pattern_vars(it.items):
                if nm not in names:
                    names.append(nm)
    return names


def _match_seq(
    pat: Sequence[_PatItem],
    tokens: Sequence[Token],
    pos: int,
    env: Dict[str, _BindVal],
) -> Optional[Tuple[int, Dict[str, _BindVal]]]:
    """Match `pat` against `tokens[pos:]`, returning `(end_pos, new_env)` or `None`."""
    if not pat:
        return pos, env

    head = pat[0]
    rest = pat[1:]

    if isinstance(head, _Lit):
        if pos >= len(tokens) or not _match_token(tokens[pos], head.kind, head.text):
            return None
        return _match_seq(rest, tokens, pos + 1, env)

    if isinstance(head, _Group):
        if pos >= len(tokens) or tokens[pos].kind != head.open_kind:
            return None
        try:
            inner, after = _read_group(tokens, pos)
        except CompileError:
            return None
        res = _match_seq(head.items, inner, 0, dict(env))
        if res is None or res[0] != len(inner):
            return None
        return _match_seq(rest, tokens, after, res[1])

    if isinstance(head, _Frag):
        stop = _next_boundary(rest)
        cap = _capture_fragment(head.spec, tokens, pos, stop_at=stop)
        if cap is None:
            return None
        cap_toks, after = cap
        new_env = dict(env)
        new_env[head.name] = _TokVal(cap_toks)
        return _match_seq(rest, tokens, after, new_env)

    if isinstance(head, _Rep):
        rep_vars = _collect_pattern_vars(head.items)
        if head.op == "?":
            # Try 1 occurrence first (greedy), then 0.
            one = _match_seq(head.items, tokens, pos, {})
            if one is not None:
                after1, sub_env = one
                new_env = dict(env)
                for vn in rep_vars:
                    new_env[vn] = _RepVal([sub_env[vn]] if vn in sub_env else [])
                res = _match_seq(rest, tokens, after1, new_env)
                if res is not None:
                    return res
            new_env = dict(env)
            for vn in rep_vars:
                new_env[vn] = _RepVal([])
            return _match_seq(rest, tokens, pos, new_env)

        # `*` or `+`: collect iterations greedily, then backtrack if `rest` fails.
        min_iters = 1 if head.op == "+" else 0
        states: List[Tuple[int, List[Dict[str, _BindVal]]]] = [(pos, [])]
        cur_pos = pos
        cur_iters: List[Dict[str, _BindVal]] = []

        while True:
            iter_pos = cur_pos
            if cur_iters and head.sep is not None:
                if iter_pos >= len(tokens) or not _match_token(tokens[iter_pos], head.sep[0], head.sep[1]):
                    break
                iter_pos += 1
            step = _match_seq(head.items, tokens, iter_pos, {})
            if step is None:
                break
            next_pos, sub_env = step
            if next_pos == cur_pos:
                # Prevent infinite loop on empty repetition matches.
                break
            cur_iters = cur_iters + [sub_env]
            cur_pos = next_pos
            states.append((cur_pos, cur_iters))

        for end_pos, iters in reversed(states):
            if len(iters) < min_iters:
                continue
            new_env = dict(env)
            for vn in rep_vars:
                new_env[vn] = _RepVal([it[vn] for it in iters if vn in it])
            res = _match_seq(rest, tokens, end_pos, new_env)
            if res is not None:
                return res
        return None

    return None


# --------------------------------------------------------------- transcriber

def _find_rep_vars_in_template(tokens: Sequence[Token], env: Dict[str, _BindVal]) -> List[str]:
    names: List[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        t = tokens[i]
        if t.kind == "DOLLAR" and i + 1 < n:
            nxt = tokens[i + 1]
            if nxt.kind == "IDENT":
                if nxt.text in env and isinstance(env[nxt.text], _RepVal) and nxt.text not in names:
                    names.append(nxt.text)
                i += 2
                continue
            if nxt.kind == "(":
                inner, after = _read_group(tokens, i + 1)
                for nm in _find_rep_vars_in_template(inner, env):
                    if nm not in names:
                        names.append(nm)
                i = after
                continue
        i += 1
    return names


def _collect_template_let_locals(template: Sequence[Token]) -> List[str]:
    """Collect local variable names introduced by `let` / `let mut` in a macro template."""
    names: List[str] = []
    seen = set()
    i = 0
    n = len(template)
    while i < n:
        t = template[i]
        if t.kind == "DOLLAR" and i + 1 < n and template[i + 1].kind == "IDENT":
            i += 2
            continue
        if t.kind == "LET":
            j = i + 1
            if j < n and template[j].kind == "MUT":
                j += 1
            if j < n and template[j].kind == "IDENT":
                nm = template[j].text
                if nm != "_" and nm not in seen:
                    seen.add(nm)
                    names.append(nm)
                i = j + 1
                continue
            if j < n and template[j].kind == "(":
                try:
                    inner, after = _read_group(template, j)
                except CompileError:
                    i += 1
                    continue
                for k, tok in enumerate(inner):
                    if tok.kind == "IDENT" and tok.text != "_":
                        prev_k = inner[k - 1].kind if k > 0 else ""
                        next_k = inner[k + 1].kind if k + 1 < len(inner) else ""
                        if prev_k not in ("::", "DOLLAR") and next_k != "::":
                            if tok.text not in seen:
                                seen.add(tok.text)
                                names.append(tok.text)
                i = after
                continue
        i += 1
    return names


def _gensym_template(template: Sequence[Token], rename: Dict[str, str]) -> List[Token]:
    """Rename hygienic template-local identifiers before metavariable substitution."""
    out: List[Token] = []
    n = len(template)
    for i, t in enumerate(template):
        if t.kind == "IDENT" and t.text in rename:
            prev_k = template[i - 1].kind if i > 0 else ""
            next_k = template[i + 1].kind if i + 1 < n else ""
            if prev_k not in (".", "::", "DOLLAR") and next_k not in ("::", "!"):
                new_name = rename[t.text]
                out.append(Token(
                    "IDENT", new_name, new_name,
                    t.line, t.col, t.end_line, t.end_col, t.file,
                ))
                continue
        out.append(t)
    return out


def _transcribe(
    template: Sequence[Token],
    env: Dict[str, _BindVal],
    call_span: Optional[A.Span] = None,
    budget=None,
) -> List[Token]:
    out: List[Token] = []
    i = 0
    n = len(template)
    while i < n:
        t = template[i]
        if t.kind == "DOLLAR" and i + 1 < n:
            nxt = template[i + 1]
            if nxt.kind == "IDENT":
                val = env.get(nxt.text)
                if isinstance(val, _TokVal):
                    if budget:
                        budget.charge(len(val.tokens), call_span or t.span)
                    out.extend(val.tokens)
                    i += 2
                    continue
                if isinstance(val, _RepVal):
                    raise CompileError(
                        f"variable `${nxt.text}` is still repeating at this depth",
                        span=nxt.span,
                    )
                raise CompileError(
                    f"unknown macro metavariable `${nxt.text}`",
                    span=nxt.span,
                )
            if nxt.kind == "(":
                inner, after = _read_group(template, i + 1)
                if after >= n:
                    raise CompileError(
                        "expected `*`, `+`, or `?` after repetition template",
                        span=t.span,
                    )
                sep_tok: Optional[Token] = None
                if template[after].text in ("*", "+", "?"):
                    op = template[after].text
                    i = after + 1
                else:
                    if after + 1 >= n or template[after + 1].text not in ("*", "+", "?"):
                        raise CompileError(
                            f"expected repetition operator (`*`, `+`, `?`), found `{template[after].text}`",
                            span=template[after].span,
                        )
                    sep_tok = template[after]
                    op = template[after + 1].text
                    i = after + 2
                rep_vars = _find_rep_vars_in_template(inner, env)
                if not rep_vars:
                    raise CompileError(
                        "macro repetition contains no repeating metavariable",
                        span=t.span,
                    )
                lengths = {len(env[vn].iters) for vn in rep_vars}  # type: ignore[union-attr]
                if len(lengths) > 1:
                    raise CompileError(
                        "meta-variable repeats different number of times than others",
                        span=t.span,
                    )
                count = next(iter(lengths))
                if op == "+" and count == 0:
                    raise CompileError(
                        "repetition with `+` matched zero times",
                        span=t.span,
                    )
                for k in range(count):
                    if k > 0 and sep_tok is not None:
                        if budget:
                            budget.charge(1, call_span or t.span)
                        out.append(_clone_token(sep_tok, call_span))
                    sub_env = dict(env)
                    for vn in rep_vars:
                        rv = env[vn]
                        assert isinstance(rv, _RepVal)
                        sub_env[vn] = rv.iters[k]
                    out.extend(_transcribe(inner, sub_env, call_span, budget))
                continue
            # Escaped `$$` -> `$`
            if budget:
                budget.charge(1, call_span or t.span)
            out.append(nxt)
            i += 2
            continue
        if budget:
            budget.charge(1, call_span or t.span)
        out.append(t)
        i += 1
    return out


# --------------------------------------------------------------- public API

class MacroExpander:
    """Expands declarative `macro_rules!` invocations in `lexer.Token` streams."""

    def __init__(
        self,
        macros: Optional[Union[Dict[str, A.MacroRules], Sequence[A.MacroRules]]] = None,
        max_depth: int = 64,
        max_tokens: int = 500_000,
    ):
        self.macros: Dict[str, A.MacroRules] = {}
        self.max_depth = max_depth
        self.remaining_tokens = max_tokens
        self._hygiene_counter = 0
        if isinstance(macros, dict):
            for k, v in macros.items():
                self.macros[k] = v
        elif macros:
            for m in macros:
                self.register(m)

    def charge(self, count, span):
        """Bound total transcription, including nested calls and siblings."""
        self.remaining_tokens -= count
        if self.remaining_tokens < 0:
            raise CompileError("macro expansion exceeded the token limit", span=span)

    def register(self, macro_def: A.MacroRules) -> None:
        self.macros[macro_def.name] = macro_def

    def expand_invocation(
        self,
        macro_def: A.MacroRules,
        args_tokens: Sequence[Token],
        call_span: Optional[A.Span] = None,
        depth: int = 0,
    ) -> List[Token]:
        if depth > self.max_depth:
            raise CompileError(
                f"recursion limit reached while expanding `{macro_def.name}!`",
                span=call_span or macro_def.span,
            )
        for arm in macro_def.rules:
            pat = _parse_pattern(arm["pattern"])
            res = _match_seq(pat, args_tokens, 0, {})
            if res is not None and res[0] == len(args_tokens):
                template = arm["body"]
                local_names = _collect_template_let_locals(template)
                if local_names:
                    self._hygiene_counter += 1
                    mid = self._hygiene_counter
                    rename = {nm: f"__rip_m{mid}_{nm}" for nm in local_names}
                    template = _gensym_template(template, rename)
                expanded = _transcribe(template, res[1], call_span, self)
                return self.expand_tokens(expanded, depth=depth + 1)
        raise CompileError(
            f"no rules expected the tokens supplied to `{macro_def.name}!`",
            span=call_span or (args_tokens[0].span if args_tokens else macro_def.span),
        )

    def expand_tokens(self, tokens: Sequence[Token], depth: int = 0) -> List[Token]:
        if depth > self.max_depth:
            span = tokens[0].span if tokens else None
            raise CompileError(
                "recursion limit reached while expanding macros",
                span=span,
            )
        out: List[Token] = []
        i = 0
        n = len(tokens)
        while i < n:
            t = tokens[i]
            # Register and skip `macro_rules! name { ... }` definitions if present.
            if (
                t.kind == "IDENT"
                and t.text == "macro_rules"
                and i + 3 < n
                and tokens[i + 1].kind == "!"
                and tokens[i + 2].kind == "IDENT"
                and tokens[i + 3].kind in _PAIRS
            ):
                from .parser import Parser
                outer_inner, after = _read_group(tokens, i + 3)
                sub_toks = list(tokens[i:after])
                if after < n and tokens[i + 3].kind != "{" and tokens[after].kind == ";":
                    sub_toks.append(tokens[after])
                    after += 1
                eof = Token("EOF", "", None, t.line, t.col, t.end_line, t.end_col, t.file)
                macro_def = Parser(sub_toks + [eof]).parse_macro_rules()
                self.register(macro_def)
                i = after
                continue

            # Expand registered macro invocations `name ! <delim ...>`
            if (
                t.kind == "IDENT"
                and t.text in self.macros
                and i + 2 < n
                and tokens[i + 1].kind == "!"
                and tokens[i + 2].kind in _PAIRS
            ):
                macro_def = self.macros[t.text]
                args_toks, after = _read_group(tokens, i + 2)
                expanded = self.expand_invocation(
                    macro_def, args_toks, call_span=t.span, depth=depth
                )
                out.extend(expanded)
                i = after
                continue

            out.append(t)
            i += 1
        return out


def _escape_str(value: str) -> str:
    out = ['"']
    for ch in value:
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append('\\"')
        elif ch == "\n":
            out.append("\\n")
        elif ch == "\r":
            out.append("\\r")
        elif ch == "\t":
            out.append("\\t")
        elif ch == "\0":
            out.append("\\0")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _escape_char(value: str) -> str:
    if value == "\\":
        return "'\\\\'"
    if value == "'":
        return "'\\''"
    if value == "\n":
        return "'\\n'"
    if value == "\r":
        return "'\\r'"
    if value == "\t":
        return "'\\t'"
    if value == "\0":
        return "'\\0'"
    return f"'{value}'"


def _tokens_to_source(tokens: Sequence[Token]) -> str:
    """Render a token stream back to valid Rust source text, preserving lines."""
    parts: List[str] = []
    prev: Optional[Token] = None
    for tok in tokens:
        if tok.kind == "EOF":
            break
        if tok.kind == "STR":
            piece = _escape_str(str(tok.value))
        elif tok.kind == "CHAR":
            piece = _escape_char(str(tok.value))
        else:
            piece = tok.text
        if prev is not None:
            if tok.line > prev.end_line:
                parts.append("\n")
            else:
                parts.append(" ")
        parts.append(piece)
        prev = tok
    return "".join(parts)


def preprocess_macros(source: str, filename: str = "<input>", max_depth: int = 64) -> str:
    """Expand declarative `macro_rules!` definitions/invocations in `source`.

    Fast-paths immediately (returning `source` unchanged) when `macro_rules`
    does not appear in `source`, adding negligible overhead to normal builds.
    """
    if "macro_rules" not in source:
        return source
    from .lexer import lex
    tokens = lex(source, filename)
    expanded = expand_macros(tokens, max_depth=max_depth)
    return _tokens_to_source(expanded)


def expand_invocation(
    macro_def: A.MacroRules,
    args_tokens: Sequence[Token],
    macros: Optional[Union[Dict[str, A.MacroRules], Sequence[A.MacroRules]]] = None,
    max_depth: int = 64,
) -> List[Token]:
    return MacroExpander(macros=macros, max_depth=max_depth).expand_invocation(
        macro_def, args_tokens
    )


def expand_macros(
    tokens: Sequence[Token],
    rules: Optional[Union[Dict[str, A.MacroRules], Sequence[A.MacroRules]]] = None,
    max_depth: int = 64,
) -> List[Token]:
    return MacroExpander(macros=rules, max_depth=max_depth).expand_tokens(tokens)
