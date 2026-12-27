"""Typed constant evaluation for initializers, array lengths and repeats.

Only AST nodes in this module can execute at compile time. Values carry their
Rust types so a cast, a shift or a call through a local preserves its width.
Each top-level evaluation has a finite work budget, including nested calls.
"""
from __future__ import annotations

import math
import operator
from collections import ChainMap
from dataclasses import fields, is_dataclass
from typing import NamedTuple

from . import ast_nodes as A
from .types import compact_tuple, unwrap_generic
from .checker_types import array_parts, base, int_spec, is_float, is_int, is_numeric, slice_elem, tuple_elems
from .diagnostics import CompileError
from .numeric import cast_literal_hint, numeric_bindings
from .runtime import (_rp_f2i, _rp_f32, _rp_fdiv, _rp_fmod, _rp_int_lims,
                      _rp_sat_int, _rp_wrap_int)


class ConstSome(NamedTuple):
    item: object


class ConstRecord(NamedTuple):
    name: str
    fields: tuple


class _Value(NamedTuple):
    ty: str
    data: object


_UNIT = _Value("()", None)
_COMPARE = {"==": operator.eq, "!=": operator.ne, "<": operator.lt, ">": operator.gt,
            "<=": operator.le, ">=": operator.ge}
_ARITHMETIC = {"+": operator.add, "-": operator.sub, "*": operator.mul}
_BITWISE = {"&": operator.and_, "|": operator.or_, "^": operator.xor}


class _Jump(Exception):
    def __init__(self, kind, value=_UNIT):
        self.kind, self.value = kind, value


def _invalid(message, node):
    return CompileError(message, code="E0080", span=node.span)


def _expected(expected, value, node):
    if expected == "&[u8]" and isinstance(value.data, bytes):
        return _Value(expected, value.data)
    if expected and expected != "_" and expected != value.ty and not (
            expected == "&str" and value.ty == "str"):
        raise CompileError(f"mismatched types: expected `{expected}`, found `{value.ty}`",
                           code="E0308", span=node.span)
    return value


def _number(ty, value, node, *, literal=False):
    if is_int(ty):
        lo, hi = _rp_int_lims(*int_spec(ty))
        if not lo <= value <= hi:
            if literal:
                raise CompileError(f"literal out of range for `{ty}`", span=node.span)
            raise _invalid(f"arithmetic overflow computing a value of type `{ty}`", node)
    elif ty == "f32":
        value = _rp_f32(value)
    return _Value(ty, value)


def _binary(op, left, right, node):
    ty, a = left
    b = right.data
    if op in ("<<", ">>") and is_int(ty) and is_int(right.ty):
        bits, signed = int_spec(ty)
        if not 0 <= b < bits:
            raise _invalid(f"attempt to shift by `{b}`, which would overflow", node)
        shifted = a << b if op == "<<" else a >> b
        return _Value(ty, _rp_wrap_int(shifted, bits, signed))
    if op in _COMPARE:
        _expected(ty, right, node)
        return _Value("bool", _COMPARE[op](a, b))
    if op in _BITWISE and (is_int(ty) or ty == "bool"):
        _expected(ty, right, node)
        return _Value(ty, _BITWISE[op](a, b))
    if not is_numeric(ty) or not is_numeric(right.ty):
        raise CompileError(f"cannot apply `{op}` to `{ty}` and `{right.ty}`",
                           code="E0369", span=node.span)
    _expected(ty, right, node)
    if op in _ARITHMETIC:
        return _number(ty, _ARITHMETIC[op](a, b), node)
    if op in ("/", "%"):
        if is_float(ty):
            return _number(ty, (_rp_fdiv if op == "/" else _rp_fmod)(a, b), node)
        if b == 0:
            raise _invalid("attempt to divide by zero", node)
        lo, _ = _rp_int_lims(*int_spec(ty))
        if a == lo and b == -1:
            raise _invalid("attempt to calculate with overflow", node)
        q = abs(a) // abs(b)
        if (a < 0) != (b < 0):
            q = -q
        return _Value(ty, q if op == "/" else a - q * b)
    raise CompileError(f"unsupported constant operator `{op}`", span=node.span)


def _cast(value, dst, node):
    src, v = value
    if src == dst:
        return value
    if is_int(dst):
        if is_float(src):
            return _Value(dst, _rp_f2i(v, *int_spec(dst)))
        if src == "char":
            v = ord(v)
        if is_int(src) or src in ("bool", "char"):
            return _Value(dst, _rp_wrap_int(int(v), *int_spec(dst)))
    if is_float(dst) and is_numeric(src):
        return _number(dst, float(v), node)
    if dst == "char" and src == "u8":
        return _Value(dst, chr(v))
    code = "E0604" if dst == "char" else ("E0054" if dst == "bool" else "E0605")
    raise CompileError(f"cannot cast `{src}` as `{dst}`", code=code, span=node.span)


def primitive_constant(parts):
    """Return the Rust type and value for supported primitive constants."""
    if len(parts) != 2:
        return None
    ty, name = parts
    if is_int(ty):
        if name == "BITS":
            return _Value("u32", int_spec(ty)[0])
        if name in ("MIN", "MAX"):
            return _Value(ty, _rp_int_lims(*int_spec(ty))[int(name == "MAX")])
    if is_float(ty) and name in ("NAN", "INFINITY", "NEG_INFINITY"):
        return _Value(ty, {"NAN": math.nan, "INFINITY": math.inf, "NEG_INFINITY": -math.inf}[name])
    return None


class ConstEvaluator:
    MAX_STEPS = 250_000
    MAX_DEPTH = 64
    MAX_ARRAY = 1_000_000

    def __init__(self, checker):
        self.checker = checker
        items = checker.program.items
        self.functions = {f.name: f for f in items if isinstance(f, A.FnDecl)}
        self.records = {s.name: s for s in items if isinstance(s, A.StructDecl)}
        self.constants = {c.name: c for c in items if isinstance(c, A.ConstDecl)}
        self.lengths = {k: v for item in items for k, v in getattr(item, "array_lengths", {}).items()}
        self.resolved_lengths = {}
        self.active = []
        self.steps = self.depth = self.array_items = 0

    def _tick(self, node):
        self.steps += 1
        if self.steps > self.MAX_STEPS:
            raise _invalid("constant evaluation exceeded the step limit", node)

    def _start(self):
        if not self.active and not self.depth:
            self.steps = self.array_items = 0

    def _check_size(self, value, node):
        """Bound materialized size, including sharing in nested repeats.

        Python's [inner] * n stores pointers. A Rust array contains all n
        values, and expanding the tree in the backend can be exponentially
        more expensive than allocating one Python list. Count shared
        subtrees once and charge each occurrence at its full size.
        """
        sizes = {}

        def size(data):
            if not isinstance(data, (tuple, list)):
                return 1
            key = id(data)
            if key not in sizes:
                if isinstance(data, ConstRecord):
                    children = (field.data for _, field in data.fields)
                else:
                    children = data
                total = 0
                for child in children:
                    total += size(child)
                    if total > self.MAX_ARRAY:
                        raise _invalid("aggregate is too large for constant evaluation", node)
                sizes[key] = max(total, 1)
            return sizes[key]

        size(value.data)

    def constant(self, name, node):
        if name in self.checker.consts:
            return _Value(*self.checker.consts[name])
        item = self.constants.get(name)
        if item is None:
            if self.checker.lookup(name) is not None:
                raise CompileError("attempt to use a non-constant value in a constant",
                                   code="E0435", span=node.span)
            raise CompileError(f"cannot find value `{name}` in this scope", code="E0425", span=node.span)
        if name in self.active:
            cycle = self.active[self.active.index(name):] + [name]
            raise CompileError(f"cycle detected when evaluating `{name}`", code="E0391",
                               span=node.span, note=" -> ".join(cycle))
        if len(self.active) >= self.MAX_DEPTH:
            raise _invalid("constant evaluation exceeded the recursion limit", node)
        self._start()
        self.active.append(name)
        try:
            ty = self.checker.norm_type(item.ty)
            value = self.evaluate(item.expr, ty)
            item.ty, item.evaluated = ty, value.data
            self.checker.consts[name] = (ty, value.data)
            return _Value(ty, value.data)
        finally:
            self.active.pop()

    def length(self, key):
        if key not in self.resolved_lengths:
            expr = self.lengths[key]
            self.resolved_lengths[key] = self.evaluate(expr, "usize").data
        return self.resolved_lengths[key]

    def evaluate(self, expr, hint=None):
        self._start()
        try:
            value = _expected(hint, self._expr(expr, ChainMap(), hint), expr)
            self._check_size(value, expr)
            return value
        except _Jump as jump:
            raise CompileError(f"`{jump.kind}` outside a valid constant context",
                               code="E0268" if jump.kind != "return" else "E0572",
                               span=expr.span) from None
        except RecursionError:
            raise _invalid("constant evaluation exceeded the recursion limit", expr) from None

    def validate_calls(self, node):
        """Reject non-const calls even when control flow skips them."""
        if isinstance(node, A.Call) and isinstance(node.callee, A.Ident):
            target = self.functions.get(node.callee.name)
            if target and not target.is_const:
                raise CompileError(f"cannot call non-const fn `{target.name}` in constants",
                                   code="E0015", span=node.span)
            if target:
                self.checker.referenced.add(target.name)
        if isinstance(node, (list, tuple)):
            for child in node:
                self.validate_calls(child)
        elif is_dataclass(node) and not isinstance(node, A.Span):
            for field in fields(node):
                if field.name != "span":
                    self.validate_calls(getattr(node, field.name))

    def _expr(self, e, env, hint=None):
        self._tick(e)
        if isinstance(e, A.IntLit):
            ty = e.suffix or (hint if is_int(hint) else "i32")
            return _number(ty, e.value, e, literal=True)
        if isinstance(e, A.FloatLit):
            ty = e.suffix or (hint if is_float(hint) else "f64")
            return _number(ty, e.value, e, literal=True)
        if isinstance(e, A.BoolLit):
            return _Value("bool", e.value)
        if isinstance(e, A.CharLit):
            return _Value("char", e.value)
        if isinstance(e, A.ByteStrLit):
            return _Value(f"&[u8;{len(e.value)}]", e.value)
        if isinstance(e, A.StrLit):
            return _Value("&str" if hint == "&str" else "str", e.value)
        if isinstance(e, A.Ident):
            if e.name == "None" and hint and unwrap_generic(hint, "Option") is not None:
                return _Value(hint, None)
            return env[e.name] if e.name in env else self.constant(e.name, e)
        if isinstance(e, A.Path):
            prim = primitive_constant(e.parts)
            if prim is not None:
                return prim
            raise CompileError(f"unknown constant `{'::'.join(e.parts)}`", code="E0425", span=e.span)
        if isinstance(e, A.Cast):
            return _cast(self._expr(e.expr, env, cast_literal_hint(e.expr, e.ty)), e.ty, e)
        if isinstance(e, A.Unary):
            if e.op == "&" and isinstance(e.expr, A.ArrayLit):
                # Promote shared array literals, allowing the expected
                # element type to constrain every unsuffixed initializer.
                element = slice_elem(base(hint)) if hint else None
                array = self._expr(e.expr, env, hint)
                if element and hint.startswith("&["):
                    return _Value(hint, array.data)
                return _Value("&" + array.ty, array.data)
            if e.op == "-" and isinstance(e.expr, A.IntLit):
                ty = e.expr.suffix or (hint if is_int(hint) else "i32")
                if int_spec(ty)[1]:
                    return _number(ty, -e.expr.value, e, literal=True)
            ty, value = self._expr(e.expr, env, hint)
            if e.op == "-" and (is_float(ty) or (is_int(ty) and int_spec(ty)[1])):
                return _number(ty, -value, e)
            if e.op == "!" and ty == "bool":
                return _Value(ty, not value)
            if e.op == "!" and is_int(ty):
                return _Value(ty, _rp_wrap_int(~value, *int_spec(ty)))
            raise CompileError(f"cannot apply unary operator `{e.op}` to type `{ty}`",
                               code="E0600", span=e.span)
        if isinstance(e, A.Binary):
            if e.op in ("&&", "||"):
                left = _expected("bool", self._expr(e.left, env), e.left)
                if left.data == (e.op == "||"):
                    return left
                return _expected("bool", self._expr(e.right, env), e.right)
            left_hint = None if e.op in _COMPARE else hint
            if left_hint is None and e.op not in ("<<", ">>"):
                if isinstance(e.right, A.Ident) and e.right.name in env:
                    left_hint = env[e.right.name].ty
                elif isinstance(e.right, (A.IntLit, A.FloatLit)) and e.right.suffix:
                    left_hint = e.right.suffix
            left = self._expr(e.left, env, left_hint)
            right = self._expr(e.right, env, None if e.op in ("<<", ">>") else left.ty)
            return _binary(e.op, left, right, e)
        if isinstance(e, A.ArrayLit):
            parts = array_parts(base(hint)) if hint else None
            elem = parts[0] if parts else (slice_elem(base(hint)) if hint else None)
            values = []
            if e.repeat:
                value = self._expr(e.items[0], env, elem)
                elem = _expected(elem, value, e.items[0]).ty
                length = _expected("usize", self._expr(e.items[1], env, "usize"), e.items[1]).data
                self.array_items += length
                if self.array_items > self.MAX_ARRAY:
                    raise _invalid("array is too large for constant evaluation", e)
                values = [value.data] * length
            else:
                for expr in e.items:
                    value = self._expr(expr, env, elem)
                    inferred = _expected(elem, value, expr).ty
                    elem = elem or inferred
                    values.append(value.data)
            if not elem:
                raise CompileError("type annotations needed", code="E0282", span=e.span)
            return _Value(f"[{elem};{len(values)}]", values)
        if isinstance(e, A.TupleLit):
            hints = tuple_elems(hint) if hint else ()
            values = [self._expr(x, env, hints[i] if i < len(hints) else None)
                      for i, x in enumerate(e.items)]
            return _Value(compact_tuple(x.ty for x in values), tuple(x.data for x in values))
        if isinstance(e, A.Index):
            ty, data = self._expr(e.recv, env)
            index = _expected("usize", self._expr(e.index, env, "usize"), e.index).data
            parts = array_parts(base(ty))
            if slice_elem(base(ty)) and isinstance(data, (list, bytes)):
                parts = (slice_elem(base(ty)), len(data))
            if ty == "&[u8]" and isinstance(data, bytes):
                parts = ("u8", len(data))
            if not parts:
                raise CompileError(f"cannot index into a value of type `{ty}`", code="E0608", span=e.span)
            if index >= len(data):
                raise _invalid(f"index out of bounds: the length is {len(data)} but the index is {index}", e)
            return _Value(parts[0], data[index])
        if isinstance(e, A.StructLit):
            decl = self.records.get(e.name)
            if not decl or e.update is not None or decl.tparams:
                raise CompileError("unsupported record initializer in constant", span=e.span)
            values = {}
            types = dict(decl.fields)
            for name, expr in e.fields:
                ty = self.checker.norm_type(types.get(name))
                values[name] = _expected(ty, self._expr(expr, env, ty), expr)
            if not set(types).issubset(values):
                raise CompileError("missing fields in constant initializer", code="E0063", span=e.span)
            record = ConstRecord(e.name, tuple((k, values[k]) for k in types))
            return _Value(e.name, record)
        if isinstance(e, A.Field) and not e.name.isdecimal():
            obj = self._expr(e.recv, env).data
            if isinstance(obj, ConstRecord) and e.name in dict(obj.fields):
                return dict(obj.fields)[e.name]
            raise CompileError(f"no field `{e.name}` in constant", code="E0609", span=e.span)
        if isinstance(e, A.Field) and e.name.isdecimal():
            ty, data = self._expr(e.recv, env)
            index = int(e.name)
            fields = tuple_elems(ty)
            if index >= len(fields):
                raise CompileError(f"no field `{index}` on `{ty}`", code="E0609", span=e.span)
            return _Value(fields[index], data[index])
        if isinstance(e, A.Assign):
            place = e.place
            if not isinstance(place, A.Ident) or place.name not in env:
                raise CompileError("unsupported assignment in a constant", span=e.span)
            old = env[place.name]
            rhs = self._expr(e.value, env, old.ty)
            result = _binary(e.op, old, rhs, e) if e.op else rhs
            scope = next(s for s in env.maps if place.name in s)
            scope[place.name] = _expected(old.ty, result, e)
            return _UNIT
        if isinstance(e, A.BlockExpr):
            return self._block(e.block, env, hint)
        if isinstance(e, A.IfExpr):
            cond = _expected("bool", self._expr(e.cond, env), e.cond)
            chosen = e.then if cond.data else e.els
            if chosen is None:
                return _UNIT
            if isinstance(chosen, A.Block):
                return self._block(chosen, env, hint)
            return self._expr(chosen, env, hint)
        if isinstance(e, A.MatchExpr):
            value = self._expr(e.scrut, env)
            for arm in e.arms:
                bindings = self._match(arm.pattern, value)
                if bindings is None:
                    continue
                local = env.new_child(bindings)
                if arm.guard and not _expected("bool", self._expr(arm.guard, local), arm.guard).data:
                    continue
                return self._block(arm.body, local, hint)
            raise CompileError("non-exhaustive constant match", code="E0004", span=e.span)
        if isinstance(e, A.Return):
            ty = env.get("$return")
            raise _Jump("return", self._expr(e.expr, env, ty) if e.expr is not None else _UNIT)
        if isinstance(e, A.Break):
            raise _Jump("break", self._expr(e.value, env, env.get("$break")) if e.value else _UNIT)
        if isinstance(e, A.Continue):
            raise _Jump("continue")
        if isinstance(e, (A.Loop, A.While)):
            local = env.new_child({"$break": hint})
            while isinstance(e, A.Loop) or _expected("bool", self._expr(e.cond, env), e.cond).data:
                self._tick(e)
                try:
                    self._block(e.body, local)
                except _Jump as jump:
                    if jump.kind == "break":
                        return jump.value
                    if jump.kind != "continue":
                        raise
            return _UNIT
        if isinstance(e, A.Call) and isinstance(e.callee, A.Ident):
            if e.callee.name == "Some" and "Some" not in self.functions:
                self._arity(e, 1)
                inner = unwrap_generic(hint, "Option") if hint else None
                item = _expected(inner, self._expr(e.args[0], env, inner), e.args[0])
                return _Value(f"Option<{inner or item.ty}>", ConstSome(item))
            return self._call(e, env)
        if isinstance(e, A.MethodCall):
            return self._method(e, env, hint)
        if isinstance(e, A.Macro) and e.name in ("panic", "unreachable", "assert"):
            if e.name == "assert" and _expected("bool", self._expr(e.args[0], env), e.args[0]).data:
                return _UNIT
            raise _invalid("evaluation panicked: " + (e.fmt or e.name), e)
        raise CompileError("this expression is not supported in constants", code="E0015", span=e.span)

    def _match(self, pattern, value):
        if isinstance(pattern, A.PatWild):
            return {}
        if isinstance(pattern, A.PatPath) and unwrap_generic(value.ty, "Option") is not None:
            if pattern.parts[-1] == "None":
                return {} if value.data is None else None
            if pattern.parts[-1] == "Some" and len(pattern.sub) == 1:
                return self._match(pattern.sub[0], value.data.item) if isinstance(value.data, ConstSome) else None
        if isinstance(pattern, A.PatRange):
            for endpoint in (pattern.start, pattern.end):
                if endpoint and type(value.data) is not type(endpoint.value):
                    raise CompileError("mismatched pattern range endpoint", code="E0308", span=endpoint.span)
            if pattern.start and value.data < pattern.start.value:
                return None
            if pattern.end and (value.data > pattern.end.value or
                                (not pattern.inclusive and value.data == pattern.end.value)):
                return None
            return {}
        if isinstance(pattern, A.PatLit):
            return {} if pattern.value == value.data else None
        if isinstance(pattern, A.PatIdent):
            return {pattern.name: value}
        if isinstance(pattern, A.PatOr):
            for alt in pattern.alts:
                bindings = self._match(alt, value)
                if bindings is not None:
                    return bindings
            return None
        if isinstance(pattern, A.PatSlice):
            from .pattern_ir import SliceLayout
            parts = array_parts(value.ty)
            if not parts:
                raise CompileError("expected an array in constant pattern",
                                   code="E0529", span=pattern.span)
            layout = SliceLayout.build(pattern, *parts)
            merged = {}
            for pat, i in zip(pattern.items, layout.projections()):
                data = (value.data[layout.prefix:layout.width - layout.suffix]
                        if i is None else value.data[i])
                bindings = self._match(pat, _Value(layout.projected_type(i), data))
                if bindings is None:
                    return None
                merged.update(bindings)
            return merged
        if isinstance(pattern, A.PatTuple):
            # Unit has no payload. tuple_elems also returns [] for scalars,
            # so check the type before projecting even a zero-field pattern.
            if not pattern.items:
                _expected("()", value, pattern)
                return {}
            types = tuple_elems(value.ty)
            if len(types) != len(pattern.items):
                raise CompileError(
                    f"mismatched types: expected a tuple of {len(pattern.items)} elements, "
                    f"found `{value.ty}`", code="E0308", span=pattern.span)
            merged = {}
            for pat, ty, data in zip(pattern.items, types, value.data):
                bindings = self._match(pat, _Value(ty, data))
                if bindings is None:
                    return None
                merged.update(bindings)
            return merged
        raise CompileError("unsupported pattern in constant", span=pattern.span)

    def _block(self, block, env, hint=None):
        local = env.new_child()
        hints = numeric_bindings(block, hint, env)
        for stmt in block.stmts:
            if isinstance(stmt, A.Let):
                if stmt.else_block or stmt.value is None:
                    raise CompileError("this binding is not supported in constants", span=stmt.span)
                ty = self.checker.norm_type(stmt.ty)
                val = self._expr(stmt.value, local, ty or hints.get(id(stmt)))
                val = _expected(ty, val, stmt)
                if stmt.pat:
                    bindings = self._match(stmt.pat, val)
                    if bindings is None:
                        raise CompileError("refutable pattern in local binding", code="E0005",
                                           span=stmt.pat.span)
                    local.update(bindings)
                else:
                    local[stmt.name] = val
            elif isinstance(stmt, A.ExprStmt):
                self._expr(stmt.expr, local)
            else:
                self._expr(stmt, local)
        return self._expr(block.tail, local, hint) if block.tail is not None else _UNIT

    @staticmethod
    def _arity(e, n):
        if len(e.args) != n:
            raise CompileError(f"expected {n} arguments, found {len(e.args)}",
                               code="E0061", span=e.span)

    def _call(self, e, env):
        name = e.callee.name
        fn = self.functions.get(name)
        if fn is None:
            raise CompileError(f"cannot find function `{name}` in this scope", code="E0425", span=e.span)
        self.checker.referenced.add(name)
        if not fn.is_const or fn.body is None:
            raise CompileError(f"cannot call non-const fn `{name}` in constants",
                               code="E0015", span=e.span)
        if self.depth >= self.MAX_DEPTH:
            raise _invalid("constant evaluation exceeded the recursion limit", e)
        self._arity(e, len(fn.params))
        ret = self.checker.norm_type(fn.ret)
        local = ChainMap({"$return": ret})
        for param, arg in zip(fn.params, e.args):
            ty = self.checker.norm_type(param.ty)
            local[param.name] = _expected(ty, self._expr(arg, env, ty), arg)
        self.depth += 1
        try:
            result = self._block(fn.body, local, ret)
        except _Jump as jump:
            if jump.kind != "return":
                raise CompileError(f"`{jump.kind}` outside of a loop", code="E0268", span=e.span)
            result = jump.value
        finally:
            self.depth -= 1
        return _expected(ret, result, e)

    def _method(self, e, env, hint):
        name = e.name
        ty, v = self._expr(e.recv, env, hint if name != "len" else None)
        if name == "len" and (ty in ("str", "&str") or array_parts(base(ty)) or slice_elem(base(ty)) or isinstance(v, bytes)):
            self._arity(e, 0)
            return _Value("usize", len(v.encode("utf-8")) if isinstance(v, str) else len(v))
        if name == "is_ascii" and ty in ("char", "str", "&str"):
            self._arity(e, 0)
            return _Value("bool", v.isascii())
        if is_int(ty):
            bits, signed = int_spec(ty)
            if name == "abs" and signed:
                self._arity(e, 0)
                return _number(ty, abs(v), e)
            if name in ("pow", "wrapping_pow", "saturating_pow"):
                self._arity(e, 1)
                exp = _expected("u32", self._expr(e.args[0], env, "u32"), e.args[0]).data
                if name == "wrapping_pow":
                    return _Value(ty, _rp_wrap_int(pow(v, exp, 1 << bits), bits, signed))
                # Avoid constructing a huge Python integer for an invalid pow.
                if exp > bits and abs(v) > 1:
                    result = -(1 << bits) if v < 0 and exp % 2 else 1 << bits
                else:
                    result = v ** exp
                if name == "saturating_pow":
                    result = _rp_sat_int(result, bits, signed)
                return _number(ty, result, e)
            mode, _, op = name.partition("_")
            if mode in ("wrapping", "saturating") and op in ("add", "sub", "mul"):
                self._arity(e, 1)
                other = _expected(ty, self._expr(e.args[0], env, ty), e.args[0])
                fn = {"add": operator.add, "sub": operator.sub, "mul": operator.mul}[op]
                convert = _rp_wrap_int if mode == "wrapping" else _rp_sat_int
                return _Value(ty, convert(fn(v, other.data), bits, signed))
        raise CompileError(f"cannot call method `{name}` in a constant expression",
                           code="E0015", span=e.span)
