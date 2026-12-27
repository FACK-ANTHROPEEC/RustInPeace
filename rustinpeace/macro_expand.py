"""Pure-stdlib declarative `macro_rules!` pattern matcher and token transcriber.

Operates directly on `lexer.Token` streams and `ast_nodes.MacroRules` nodes:
- Fragment specifiers include expressions, identifiers, types, paths, visibility,
  lifetimes, literals, items, attributes, statements, blocks, patterns and token trees.
- Textual scopes follow module declarations. Exported macros also resolve through
  crate paths, external crate aliases and private imports.
- Repetitions: `$( ... )*`, `$( ... )+`, `$( ... )?` with optional separator token
- Multi-arm dispatch (first matching arm wins)
- Nested delimiters (`()`, `[]`, `{}`) and recursive macro expansion with depth limit
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Sequence, Tuple, Union

from . import ast_nodes as A
from .diagnostics import CompileError
from .lexer import KEYWORDS, Token
from .configuration import BuildConfig

_PAIRS = {"(": ")", "[": "]", "{": "}"}
_CLOSERS = {")", "]", "}"}
_VALID_SPECS = {"expr", "expr_2021", "ident", "ty", "literal", "stmt", "block",
                "pat", "pat_param", "tt", "lifetime", "path", "vis", "item", "meta"}
_NAMES = {"IDENT", *KEYWORDS.values()}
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
    spec: str


@dataclass
class _RepVal:
    iters: List["_BindVal"]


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

def _repetition(tokens, index, start):
    """Decode the common repetition suffix in either side of an arm."""
    separator = None
    if index < len(tokens) and tokens[index].kind not in ("*", "+", "?"):
        separator = tokens[index]
        index += 1
    if index >= len(tokens) or tokens[index].kind not in ("*", "+", "?"):
        raise CompileError("expected `*`, `+`, or `?` after repetition", span=start.span)
    op = tokens[index].kind
    if separator and op == "?":
        raise CompileError("optional macro repetition cannot take a separator", span=separator.span)
    return separator, op, index+1


def _validate_template(tokens):
    # Check syntax eagerly, but defer cardinality to the matched invocation.
    i = 0
    while i < len(tokens):
        t = tokens[i]
        i += 1
        if t.kind != "DOLLAR":
            continue
        if i >= len(tokens):
            raise CompileError("missing variable after `$`", span=t.span)
        if tokens[i].kind == "(":
            nested, after = _read_group(tokens, i)
            _, _, i = _repetition(tokens, after, t)
            _validate_template(nested)
        else:
            i += 1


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
                separator, op, i = _repetition(tokens, after, t)
                sep = (separator.kind, separator.text) if separator else None
                items.append(_Rep(_parse_pattern(inner), sep, op))
                continue
            if nxt.kind in _NAMES:
                if i + 3 >= n or tokens[i + 2].kind != ":" or tokens[i + 3].kind not in _NAMES:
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
            raise CompileError("expected a macro matcher or repetition after `$`", span=nxt.span)
        if t.kind in _PAIRS:
            inner, after = _read_group(tokens, i)
            items.append(_Group(t.kind, _PAIRS[t.kind], _parse_pattern(inner)))
            i = after
            continue
        items.append(_Lit(t.kind, t.text))
        i += 1
    return tuple(items)


# ---------------------------------------------------------- fragment matcher

def _validate_pattern(items, span, names=None):
    """Validate all arms at definition time, including uncalled exports."""
    if names is None:
        names = set()
    nullable = True
    for index, item in enumerate(items):
        if isinstance(item, _Frag):
            if item.spec in ("expr", "expr_2021", "stmt") and index+1 < len(items):
                # Only punctuation that cannot continue an expression may
                # follow it at this depth.
                boundary = _next_boundary(items[index+1:])
                if boundary is None or boundary[0] not in ("=>", ",", ";"):
                    raise CompileError(f"invalid token after `${item.name}:{item.spec}`", span=span)
            if item.name in names and item.name != "_":
                raise CompileError(f"duplicate matcher binding `${item.name}`", span=span)
            names.add(item.name)
            nullable &= item.spec == "vis"
        elif isinstance(item, _Rep):
            empty = _validate_pattern(item.items, span, names)
            if empty and item.op != "?" and not item.sep:
                raise CompileError("repetition matches empty token tree", span=span)
            nullable &= empty or item.op != "+"
        else:
            if isinstance(item, _Group):
                _validate_pattern(item.items, span, names)
            nullable = False
    return nullable


def _next_boundary(rest: Sequence[_PatItem]) -> Optional[Tuple[str, str]]:
    if not rest:
        return None
    head = rest[0]
    if isinstance(head, _Rep):
        return _next_boundary(head.items)
    if isinstance(head, _Lit):
        return (head.kind, head.text)
    if isinstance(head, _Group):
        return (head.open_kind, head.open_kind)
    return None


def _capture_item(tokens, pos):
    """Find one item, retaining its attributes, generics and balanced body.

    The normal parser still checks the emitted item. Macro inputs can contain
    nested macro invocations, so don't attempt to resolve or expand those here.
    """
    i, n = pos, len(tokens)
    while i + 1 < n and tokens[i].kind == "#" and tokens[i + 1].kind == "[":
        _, i = _read_group(tokens, i + 1)
    if i < n and tokens[i].kind == "PUB":
        i += 1
        if i < n and tokens[i].kind == "(":
            _, i = _read_group(tokens, i)
    while i < n and tokens[i].text in {"unsafe", "async", "default"}:
        i += 1
    if i >= n:
        return None
    head = tokens[i].text
    if head == "const" and i + 1 < n and tokens[i + 1].text in {"fn", "unsafe", "extern"}:
        head = "fn"
    if head not in {"use", "type", "const", "static", "struct", "enum",
                    "fn", "mod", "trait", "impl", "extern", "union"}:
        j = i
        while j + 2 < n and tokens[j+1].kind == "::":
            j += 2
        if j + 1 >= n or tokens[j + 1].kind != "!":
            return None
    angles = 0
    while i < n:
        tok = tokens[i]
        if tok.kind == ";":
            return list(tokens[pos:i+1]), i+1
        if tok.kind in _PAIRS:
            _, i = _read_group(tokens, i)
            if (tok.kind == "{" and not angles
                    and head not in {"use", "type", "static", "const"}):
                return list(tokens[pos:i]), i
        else:
            if tok.kind == "<":
                angles += 1
            elif tok.kind == ">" and angles:
                angles -= 1
            i += 1
    return None


def _capture_fragment(
    spec: str,
    tokens: Sequence[Token],
    pos: int,
    stop_at: Optional[Tuple[str, str]] = None,
) -> Optional[Tuple[List[Token], int]]:
    """Return `(captured_tokens, next_pos)` or `None` if fragment doesn't match."""
    n = len(tokens)
    if pos < n and tokens[pos].kind.startswith("FRAGMENT_"):
        origin = tokens[pos].kind[len("FRAGMENT_"):]
        # A forwarded fragment cannot be deconstructed by a literal matcher.
        # Keep it atomic even when it is forwarded through :tt.
        if (spec in (origin, "tt") or (spec == "ty" and origin == "path")
                or (spec in ("expr", "expr_2021") and origin in ("block", "literal", "path"))
                or (spec in ("pat", "pat_param") and origin in ("literal", "path"))):
            if spec not in ("expr", "expr_2021", "ty", "pat", "pat_param"):
                return [tokens[pos]], pos+1
        else:
            return None
    if spec == "vis":
        if pos == n or tokens[pos].kind != "PUB":
            return [], pos
        end = pos + 1
        if (end + 1 < n and tokens[end].kind == "("
                and tokens[end+1].text in {"in", "crate", "self", "super"}):
            _, end = _read_group(tokens, end)
        return list(tokens[pos:end]), end
    if pos >= n:
        return None
    t = tokens[pos]
    if spec == "expr_2021":
        spec = "expr"
    if spec == "lifetime":
        return ([t], pos + 1) if t.kind == "LIFETIME" else None
    if spec == "path":
        # A sequence of segments including generic arguments on a type
        # segment or an explicit turbofish. Leave the following group alone.
        i = pos + int(t.kind == "::")
        while i < n:
            if tokens[i].kind not in ("IDENT", "SELFTYPE", "SELF", "CRATE"):
                return None
            i += 1
            if i + 1 < n and tokens[i].kind == "::" and tokens[i+1].kind == "<":
                i += 1
            if i < n and tokens[i].kind == "<":
                depth = 1
                i += 1
                while i < n and depth:
                    if tokens[i].kind in _PAIRS:
                        _, i = _read_group(tokens, i)
                        continue
                    depth += (tokens[i].kind == "<") - (tokens[i].kind == ">")
                    i += 1
                if depth:
                    return None
            if i >= n or tokens[i].kind != "::":
                return list(tokens[pos:i]), i
            i += 1
        return None

    if t.kind == "EXPR_GROUP" and spec not in ("expr", "tt"):
        return None

    if spec == "item":
        return _capture_item(tokens, pos)
    if spec == "meta":
        # SimplePath, optionally followed by a delimited token tree or = Expr.
        i = pos + int(t.kind == "::")
        if i >= n or tokens[i].kind not in _NAMES:
            return None
        i += 1
        while i + 1 < n and tokens[i].kind == "::" and tokens[i+1].kind in _NAMES:
            i += 2
        if i < n and tokens[i].kind in _PAIRS:
            _, i = _read_group(tokens, i)
        elif i < n and tokens[i].kind == "=":
            expression = _capture_fragment("expr", tokens, i + 1, stop_at)
            if expression is None:
                return None
            _, i = expression
        return list(tokens[pos:i]), i
    if spec == "ident":
        if t.kind in _NAMES and t.text != "_":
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
        "expr": {",", ";", "=>", ")", "]", "}"},
        "ty": {",", ";", "=", "=>", ")", "]", "}", "{", ":", "where", "as", "|", ">"},
        "stmt": {",", ";", "=>", "}"},
        "pat": {",", ";", "=", "=>", ")", "]", "}", "if", "in"},
        "pat_param": {",", ";", "=", "=>", ")", "]", "}", "if", "in", "|"},
    }[spec]

    i = pos
    depth = 0
    angle_depth = 0
    # Commas inside a closure parameter list and turbofish belong to
    # the expression, not the surrounding repetition or argument list.
    closure_args = False
    while i < n:
        cur = tokens[i]
        if depth == 0 and not angle_depth and spec == "expr" and cur.kind == "|":
            if closure_args:
                closure_args = False
            elif i == pos or (i == pos + 1 and t.text == "move"):
                closure_args = True
        if depth == 0 and angle_depth == 0 and not closure_args:
            if stop_at is not None and i > pos and _match_token(cur, stop_at[0], stop_at[1]):
                break
            if cur.kind in default_stops or cur.text in default_stops:
                if spec == "stmt" and cur.kind == ";" and stop_at is None:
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
        elif depth == 0:
            if cur.kind == "<" and (spec == "ty" or angle_depth or
                                    (i > pos and tokens[i - 1].kind == "::")):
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
        new_env[head.name] = _TokVal(cap_toks, head.spec)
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
        # Only offsets are needed for backtracking. Keeping a fresh list
        # of every prefix makes a long flat repetition use quadratic space.
        ends = [pos]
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
            cur_iters.append(sub_env)
            cur_pos = next_pos
            ends.append(cur_pos)

        for count in range(len(cur_iters), min_iters - 1, -1):
            end_pos = ends[count]
            iters = cur_iters[:count]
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
            if nxt.kind in _NAMES:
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


def _token_count(tokens):
    # Opaque fragments retain their full cost when a forwarded capture
    # is transcribed repeatedly, even through several macro invocations.
    return sum(_token_count(t.value) if _fragment(t) else 1 for t in tokens)


def _fragment(token):
    return token.kind == "EXPR_GROUP" or token.kind.startswith("FRAGMENT_")


def _transcribe(
    template: Sequence[Token],
    env: Dict[str, _BindVal],
    call_span: Optional[A.Span] = None,
    budget=None,
    crate=None,
) -> List[Token]:
    out: List[Token] = []
    i = 0
    n = len(template)
    while i < n:
        t = template[i]
        if t.kind == "DOLLAR" and i + 1 < n:
            nxt = template[i + 1]
            if nxt.kind == "CRATE":
                if budget:
                    budget.charge(1, call_span or t.span)
                out.append(replace(nxt, kind="IDENT", text=crate, value=crate) if crate else nxt)
                i += 2
                continue
            if nxt.kind in _NAMES:
                val = env.get(nxt.text)
                if isinstance(val, _TokVal):
                    if budget:
                        budget.charge(_token_count(val.tokens), call_span or t.span)
                    if val.spec in ("expr", "expr_2021"):
                        # A forwarded expression is a single opaque fragment.
                        # Delay parsing it until nested invocations are expanded.
                        out.append(replace(val.tokens[0], kind="EXPR_GROUP",
                                           text="", value=val.tokens))
                    elif val.tokens and val.spec in ("ty", "path", "literal", "item", "pat",
                                                    "pat_param", "block", "stmt", "meta"):
                        out.append(replace(val.tokens[0], kind="FRAGMENT_" + val.spec,
                                           text="", value=val.tokens))
                    else:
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
                sep_tok, op, i = _repetition(template, after, t)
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
                    out.extend(_transcribe(inner, sub_env, call_span, budget, crate))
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
        *, config=None, imports=None,
    ):
        self.macros: Dict[str, A.MacroRules] = {}
        self.config = config or BuildConfig()
        self.imports = imports or {}
        self.exports = {}
        self.origins = {}
        self.module_loader = None
        self.module_dirs = ()
        self.module_level = 0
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
        if not macro_def.rules:
            raise CompileError("macro definition has no rules", span=macro_def.span)
        for arm in macro_def.rules:
            pattern = _parse_pattern(arm["pattern"])
            _validate_pattern(pattern, arm.get("span", macro_def.span))
            _validate_template(arm["body"])
            arm["matcher"] = pattern
        self.macros[macro_def.name] = macro_def

    @contextmanager
    def module_scope(self, name, explicit, inherit):
        """A child sees preceding definitions, its parent sees only macro_use."""
        parent = self.macros
        self.macros = parent.copy()
        self.module_level += 1
        self.module_dirs += ((name, explicit),)
        try:
            yield
        finally:
            if inherit:
                parent.update(self.macros)
            self.macros = parent
            self.module_level -= 1
            self.module_dirs = self.module_dirs[:-1]

    def _qualified(self, prefix, name):
        if prefix == "crate":
            return self.exports.get(name)
        definition = self.imports.get(prefix, {}).get(name)
        if definition is not None:
            # The alias is local to the calling crate. Never write it back to
            # the declaration shared with a sibling crate.
            self.origins[id(definition)] = prefix
        return definition

    def _use(self, parser):
        # Let the normal parser handle aliases and grouped import syntax.
        # A use tree containing values or types needs ordinary resolution.
        if not self.exports and not any(self.imports.values()):
            return None
        try:
            uses = parser.parse_use()
        except CompileError:
            # Macro interpolation may have left opaque path fragments.
            return None
        resolved = {}
        for item in uses:
            if len(item.path) != 2:
                return None
            prefix, name = item.path
            macro = self._qualified(prefix.removeprefix("::"), name)
            if macro is None:
                return None
            alias = item.alias or name
            if alias in resolved and alias != "_":
                raise CompileError(f"duplicate import `{alias}`", code="E0252", span=item.span)
            resolved[alias] = macro
        self.macros.update(resolved)
        return parser.i if resolved else None

    def _item(self, tokens, i, depth, out):
        """Dispatch attributed declarations while preserving their source offsets."""
        from .parser import Parser

        n = len(tokens)
        parser = Parser(tokens, config=self.config)
        parser.i = i
        attrs = []
        if tokens[i].kind == "#":
            if i + 1 >= n or tokens[i+1].kind != "[":
                return None
            # Attributes on types, patterns and expressions are handled by
            # the actual parser. Inspect the following item before decoding.
            j = i
            while j + 1 < n and tokens[j].kind == "#" and tokens[j+1].kind == "[":
                _, j = _read_group(tokens, j + 1)
            if j >= n or (tokens[j].text not in {
                    "pub", "mod", "extern", "macro_rules", "use", "fn", "const", "static",
                    "struct", "enum", "type", "impl", "trait", "unsafe", "async"}
                    and (j+1 >= n or tokens[j+1].kind != "!")):
                return None
            # An attribute can itself originate from a forwarded :meta.
            outer = list(_render_fragments(tokens[i:j], grouped=False))
            eof = replace(tokens[i], kind="EOF", text="", value=None)
            parsed = Parser(outer + [eof], config=self.config).parse_attrs()
            attrs = parsed["attrs"]
            parser.i = j
        visibility = parser.parse_visibility()
        if not self.config.enabled(attrs):
            parser._skip_inactive_item()
            return parser.i
        head = parser.i
        if head >= n:
            return None
        t = tokens[head]
        names = {a.name: a for a in attrs}
        if t.kind == "USE":
            if visibility != "private":
                # Do not consume a public re-export as an ordinary private import.
                out.extend(tokens[i:head+1])
                return head+1
            return self._use(parser)
        if t.kind == "EXTERN" and "macro_use" in names and head + 2 < n and tokens[head+1].kind == "CRATE":
            prefix = tokens[head+2].text
            if prefix in self.imports:
                for name in names["macro_use"].args or self.imports[prefix]:
                    definition = self._qualified(prefix, name)
                    if definition is None:
                        raise CompileError(f"can't find macro `{name}` in crate `{prefix}`",
                                           code="E0469", span=t.span)
                    self.macros[name] = definition
            return None
        if t.kind == "MOD" and head + 2 < n and tokens[head+1].kind == "IDENT":
            name = tokens[head+1].text
            explicit = names["path"].value if "path" in names else None
            start = head + 2
            if tokens[start].kind == ";":
                if self.module_loader:
                    with self.module_scope(name, explicit, "macro_use" in names):
                        self.module_loader(name, t.span, explicit, self.module_dirs[:-1])
                out.extend(tokens[i:start+1])
                return start + 1
            if tokens[start].kind == "{":
                body, after = _read_group(tokens, start)
                out.extend(tokens[i:start+1])
                with self.module_scope(name, explicit, "macro_use" in names):
                    out.extend(self.expand_tokens(body, depth=depth+1))
                out.append(tokens[after-1])
                return after
        if t.text != "macro_rules" or head + 1 >= n or tokens[head + 1].kind != "!":
            return None
        if visibility != "private" or "derive" in names:
            raise CompileError("invalid visibility or derive attribute on macro_rules", span=t.span)
        export = names.get("macro_export")
        if export and (export.value is not None or export.args not in ([], ["local_inner_macros"])):
            raise CompileError("invalid macro_export arguments", span=export.span)
        definition = parser.parse_macro_rules()
        after = parser.i
        if tokens[head+3].kind != "{" and tokens[after-1].kind != ";":
            raise CompileError("expected `;` after macro declaration", span=definition.span)
        if export and export.args:
            for rule in definition.rules:
                rule["body"] = _qualify_helpers(rule["body"])
        self.register(definition)
        if "macro_export" in names:
            if definition.name in self.exports:
                raise CompileError(f"macro `{definition.name}` is defined multiple times",
                                   code="E0428", span=t.span)
            self.exports[definition.name] = definition
        return after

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
            pat = arm.get("matcher")
            if pat is None:
                pat = _parse_pattern(arm["pattern"])
                _validate_pattern(pat, macro_def.span)
            res = _match_seq(pat, args_tokens, 0, {})
            if res is not None and res[0] == len(args_tokens):
                template = arm["body"]
                local_names = _collect_template_let_locals(template)
                if local_names:
                    self._hygiene_counter += 1
                    mid = self._hygiene_counter
                    rename = {nm: f"__rip_m{mid}_{nm}" for nm in local_names}
                    template = _gensym_template(template, rename)
                expanded = _transcribe(template, res[1], call_span, self,
                                       self.origins.get(id(macro_def)))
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
        # Scope parsers require an EOF token even on a delimiter's interior.
        synthetic = bool(tokens and tokens[-1].kind != "EOF")
        if synthetic:
            tokens = [*tokens, replace(tokens[-1], kind="EOF", text="", value=None)]
        out: List[Token] = []
        scopes = []
        i = 0
        n = len(tokens)
        if n > 1 and tokens[0].kind == "#" and tokens[1].kind == "!":
            from .parser import Parser
            attrs = Parser(tokens, config=self.config).parse_attrs(inner=True)
            if not self.config.enabled(attrs["attrs"]):
                return list(tokens[:-1] if synthetic else tokens)
        while i < n:
            t = tokens[i]
            if synthetic and t.kind == "EOF":
                break
            if _fragment(t):
                # Expand inside the group without letting an outer token
                # capture the fragment as an identifier or literal.
                out.append(replace(t, value=self.expand_tokens(t.value, depth=depth + 1)))
                i += 1
                continue
            # Token consumers see spelling, including explicit source
            # parentheses, but never the grouping added for expression
            # precedence. Their contents are not recursively expanded.
            if (t.kind == "IDENT" and t.text == "stringify" and t.text not in self.macros
                    and i + 2 < n and tokens[i + 1].kind == "!" and tokens[i + 2].kind in _PAIRS):
                _, after = _read_group(tokens, i + 2)
                out.extend(_render_fragments(tokens[i:after], grouped=False))
                i = after
                continue
            if t.kind in ("MOD", "PUB", "USE", "#") or t.text == "macro_rules":
                after = self._item(tokens, i, depth, out)
                if after is not None:
                    i = after
                    continue
            # A qualified path bypasses textual lookup. In particular, a
            # caller-local macro must not intercept a $crate helper.
            macro_def = None
            start = i
            if t.kind == "::" and i+1 < n and (i == 0 or tokens[i-1].kind not in _NAMES):
                start += 1
            if (start + 4 < n and tokens[start + 1].kind == "::"
                    and tokens[start + 2].kind == "IDENT" and tokens[start + 3].kind == "!"
                    and tokens[start + 4].kind in _PAIRS):
                macro_def = self._qualified(tokens[start].text, tokens[start+2].text)
                start += 2
            elif (t.kind == "IDENT" and (i == 0 or tokens[i-1].kind != "::")
                  and i + 2 < n and tokens[i+1].kind == "!" and tokens[i+2].kind in _PAIRS):
                macro_def = self.macros.get(t.text)
                if macro_def is None and self.module_level == 0:
                    macro_def = self.exports.get(t.text)
            if macro_def is not None:
                args_toks, after = _read_group(tokens, start + 2)
                expanded = self.expand_invocation(
                    macro_def, args_toks, call_span=t.span, depth=depth
                )
                out.extend(expanded)
                i = after
                # An item-position macro invocation owns its terminator.
                # Keep statement semicolons for expression expansions.
                if (i < n and tokens[i].kind == ";" and tokens[after - 1].kind != "}"
                        and (not expanded or _starts_item(list(_render_fragments(expanded, grouped=False))))):
                    i += 1
                continue

            if t.kind == "{":
                scopes.append(self.macros)
                self.macros = self.macros.copy()
            elif t.kind == "}" and scopes:
                self.macros = scopes.pop()
            out.append(t)
            i += 1
        return list(_render_fragments(out, grouped=True)) if depth == 0 else out


def _qualify_helpers(tokens):
    """local_inner_macros implicitly prefixes bare helper calls with $crate::."""
    out = []
    for i, t in enumerate(tokens):
        if (t.kind == "IDENT" and (not i or tokens[i-1].kind not in ("::", "DOLLAR"))
                and i+2 < len(tokens) and tokens[i+1].kind == "!" and tokens[i+2].kind in _PAIRS):
            out.extend([replace(t, kind="DOLLAR", text="$", value=None),
                        replace(t, kind="CRATE", text="crate", value="crate"),
                        replace(t, kind="::", text="::", value=None)])
        out.append(t)
    return out


def _starts_item(tokens):
    i = 0
    while i + 1 < len(tokens) and tokens[i].kind == "#" and tokens[i + 1].kind == "[":
        _, i = _read_group(tokens, i + 1)
    if i < len(tokens) and tokens[i].kind == "PUB":
        i += 1
        if i < len(tokens) and tokens[i].kind == "(":
            _, i = _read_group(tokens, i)
    return i < len(tokens) and (tokens[i].kind in {
        "FN", "STRUCT", "ENUM", "TRAIT", "IMPL", "USE", "MOD", "STATIC", "CONST"
    } or tokens[i].text == "type")


def _render_fragments(tokens, *, grouped):
    """Materialize precedence for a parser or recover lexical token spelling."""
    for token in tokens:
        if not _fragment(token):
            yield token
            continue
        nested = token.value
        wrap = grouped and token.kind == "EXPR_GROUP" and len(nested) > 1
        if wrap:
            yield replace(token, kind="(", text="(", value=None)
        yield from _render_fragments(nested, grouped=grouped)
        if wrap:
            yield replace(nested[-1], kind=")", text=")", value=None)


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
    expanded = MacroExpander(macros=macros, max_depth=max_depth).expand_invocation(
        macro_def, args_tokens
    )
    return list(_render_fragments(expanded, grouped=False))


def expand_macros(
    tokens: Sequence[Token],
    rules: Optional[Union[Dict[str, A.MacroRules], Sequence[A.MacroRules]]] = None,
    max_depth: int = 64,
) -> List[Token]:
    return MacroExpander(macros=rules, max_depth=max_depth).expand_tokens(tokens)
