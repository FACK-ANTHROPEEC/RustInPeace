"""Type-check Option and Result methods, including ownership of the receiver."""
from . import ast_nodes as A
from .defaults import default_for
from .checker_types import base, compat, fn_type_parts, is_fn_type, type_head, unknown
from .diagnostics import CompileError
from .places import place_of
from .types import is_ref, unwrap_generic, unwrap_generic_args


class ValueMixin:
    def _check_value_copy(self, e, elem, error, rt):
        self._arity(0, e.args, e, f"method `{e.name}`")
        if not is_ref(elem):
            self.no_method(e.name, rt, e.span)
        target = base(elem)
        bound = "Copy" if e.name == "copied" else "Clone"
        if not self.satisfies_bound(target, bound):
            raise CompileError(f"the trait bound `{target}: {bound}` is not satisfied",
                               code="E0277", span=e.span)
        e.by_value = True
        return f"Option<{target}>" if error is None else f"Result<{target},{error}>"

    def _binary_value(self, e, inner, error):
        """Eager combinators share a type slot across the two operands.

        AND preserves the error, OR preserves the payload, XOR requires
        identical payloads. The other slot is allowed to change type.
        """
        arg = e.args[0]
        success = self.fresh_infer() if e.name == "and" else inner
        failure = self.fresh_infer() if e.name == "or" and error is not None else error
        ty = f"Option<{success}>" if error is None else f"Result<{success},{failure}>"
        ty = self._value_argument(arg, ty)
        e.value_args = [self.resolve_ty(t) for t in e.value_args]
        return ty

    def _value_callback(self, arg, inputs, output=None):
        """Supply contextual parameter types to a closure or function item."""
        if isinstance(arg, A.Closure):
            arg.ty = self._check_closure(arg, params=inputs)
        else:
            hint = f"fn({','.join(inputs)})->{output or '?'}"
            arg.ty = self.check_expr(arg, hint=hint)
            self.move_if_needed(arg)
        if not is_fn_type(arg.ty):
            raise CompileError(f"expected a closure, found `{arg.ty}`",
                               code="E0277", span=arg.span)
        params, result = fn_type_parts(arg.ty)
        if len(params) != len(inputs):
            raise CompileError(f"expected a closure taking {len(inputs)} arguments",
                               code="E0593", span=arg.span)
        for p, expected in zip(params, inputs):
            if not compat(expected, p):
                self.type_mismatch(expected, p, arg.span)
        if output:
            if not self.unify_ty(output, result) and not compat(output, result):
                self.type_mismatch(output, result, arg.span)
        return self.resolve_ty(result)

    def _value_argument(self, arg, expected):
        other = self.check_expr(arg, hint=expected)
        if not compat(expected, other):
            self.type_mismatch(expected, other, arg.span)
        self._check_ref_shape(expected, other, arg)
        self.unify_ty(expected, other)
        self.move_if_needed(arg)
        return self.resolve_ty(expected)

    def _check_value_method(self, e, head, args):
        opt = head == "Option"
        inner = args[0]
        error = None if opt else args[1]
        rt = f"{head}<{','.join(args)}>"
        name = e.name
        a = e.args
        e.call_kind = "builtin"
        e.value_kind = head
        e.value_args = args

        def arity(n):
            self._arity(n, a, e, f"method `{name}`")

        predicates = ("is_some", "is_none") if opt else ("is_ok", "is_err")
        if name in predicates or name == "clone":
            arity(0)
            if name in predicates and unknown(inner) and getattr(e.recv, "temporary_value", False):
                raise CompileError("type annotations needed", code="E0282", span=e.recv.span)
            return rt if name == "clone" else "bool"
        if name in ("iter", "iter_mut"):
            arity(0)
            if name == "iter_mut":
                self.require_mut_borrow(e.recv)
            prefix = "&mut " if name == "iter_mut" else "&"
            return f"Iter<{prefix}{inner}>"
        if name in ("as_ref", "as_mut"):
            arity(0)
            if name == "as_mut":
                self.require_mut_borrow(e.recv)
            prefix = "&mut " if name == "as_mut" else "&"
            return head + "<" + ",".join(prefix + t for t in args) + ">"
        if opt and name in ("take", "replace", "insert", "get_or_insert",
                            "get_or_insert_with", "get_or_insert_default", "take_if"):
            e.slot_operation = True
            e.returns_slot = name == "insert" or name.startswith("get_or_")
            self.require_mut_borrow(e.recv)
            place = place_of(e.recv)
            var = self.lookup(place.root) if place else None
            e.temporary_slot = var is None and not is_ref(e.recv.ty) and e.recv.ty != "Self"
            if var is not None and getattr(var, "declaration", None) is not None:
                var.declaration.address_taken = True
            arity(0 if name in ("take", "get_or_insert_default") else 1)
            if name == "get_or_insert_default":
                e.default = default_for(self, inner, e.span)
            elif name == "take_if":
                self._value_callback(a[0], ["&mut " + inner], "bool")
            elif name == "get_or_insert_with":
                actual = self._value_callback(a[0], [], inner)
                self.unify_ty(inner, actual)
                inner = self.resolve_ty(inner)
            elif a:
                inner = self._value_argument(a[0], inner)
            e.value_args = [inner]
            return "&mut " + inner if e.returns_slot else f"Option<{inner}>"

        # These methods take self. A Copy payload makes the wrapper Copy too.
        e.by_value = True
        if name in ("copied", "cloned"):
            return self._check_value_copy(e, inner, error, rt)
        if name in ("and", "or") or (opt and name == "xor"):
            arity(1)
            return self._binary_value(e, inner, error)
        if name == "inspect" or (not opt and name == "inspect_err"):
            arity(1)
            observed = inner if name == "inspect" else error
            self._value_callback(a[0], ["&" + observed], "()")
            return rt
        if name == "into_iter":
            arity(0)
            return f"Iter<{inner}>"
        if name in ("unwrap", "expect") or (not opt and name in ("unwrap_err", "expect_err")):
            arity(1 if name.startswith("expect") else 0)
            if a:
                ty = self.check_expr(a[0], hint="&str")
                if base(ty) not in ("str", "String"):
                    self.type_mismatch("&str", ty, a[0].span)
            return error if name.endswith("_err") else inner
        if name == "unwrap_or":
            arity(1)
            inner = self._value_argument(a[0], inner)
            if (self.borrow_target and self._is_unsuffixed_int_lit(a[0]) and inner == "i64"
                    and isinstance(e.recv, A.MethodCall) and e.recv.name == "and_then"):
                if not hasattr(self, "_deferred_parse_vars"):
                    self._deferred_parse_vars = set()
                self._deferred_parse_vars.add(self.borrow_target)
            return inner
        if name == "unwrap_or_default":
            arity(0)
            e.default = default_for(self, inner, e.span)
            return inner
        if name == "unwrap_or_else":
            arity(1)
            self._value_callback(a[0], [] if opt else [error], inner)
            return inner
        if opt and name in ("ok_or", "ok_or_else"):
            arity(1)
            if name == "ok_or_else":
                et = self._value_callback(a[0], [])
            else:
                et = self.check_expr(a[0])
                self.move_if_needed(a[0])
            return f"Result<{inner},{et}>"
        if not opt and name in ("ok", "err"):
            arity(0)
            return f"Option<{inner if name == 'ok' else error}>"
        if name in ("map", "and_then", "or_else") or (not opt and name == "map_err"):
            arity(1)
            inputs = ([] if opt else [error]) if name == "or_else" else [
                error if name == "map_err" else inner]
            out = self._value_callback(a[0], inputs)
            if name == "map":
                return f"Option<{out}>" if opt else f"Result<{out},{error}>"
            if name == "map_err":
                return f"Result<{inner},{out}>"
            oh, oa = type_head(out)
            if oh != head or not oa or len(oa) != len(args):
                self.type_mismatch(rt, out, a[0].span)
            # The unchanged variant constrains the callback signature too.
            # A compatible but unresolved slot must not survive to finalization.
            if name == "or_else":
                if not self.unify_ty(inner, oa[0]) and not compat(inner, oa[0]):
                    self.type_mismatch(inner, oa[0], a[0].span)
            elif not opt and not self.unify_ty(error, oa[1]) and not compat(error, oa[1]):
                self.type_mismatch(error, oa[1], a[0].span)
            return self.resolve_ty(out)
        if name in ("map_or", "map_or_else"):
            arity(2)
            if name == "map_or_else":
                default = self._value_callback(a[0], [] if opt else [error])
            else:
                default = self.check_expr(a[0])
                self.move_if_needed(a[0])
            self._value_callback(a[1], [inner], default)
            return default
        if opt and name == "filter":
            arity(1)
            self._value_callback(a[0], ["&" + inner], "bool")
            return rt
        if name in (("is_some_and", "is_none_or") if opt else ("is_ok_and", "is_err_and")):
            arity(1)
            self._value_callback(a[0], [error if name == "is_err_and" else inner], "bool")
            return "bool"
        if opt and name == "zip":
            arity(1)
            other = self.check_expr(a[0])
            item = unwrap_generic(other, "Option")
            if item is None:
                self.type_mismatch("Option<_>", other, a[0].span)
            self.move_if_needed(a[0])
            return f"Option<({inner},{item})>"
        if name == "flatten":
            arity(0)
            nested = unwrap_generic_args(inner, head)
            if not nested or len(nested) != len(args):
                self.no_method(name, rt, e.span)
            if not opt and not self.unify_ty(error, nested[1]):
                self.type_mismatch(error, nested[1], e.span)
            return self.resolve_ty(inner)
        if name == "transpose":
            arity(0)
            if opt:
                nested = unwrap_generic_args(inner, "Result")
                if nested and len(nested) == 2:
                    return f"Result<Option<{nested[0]}>,{nested[1]}>"
            else:
                item = unwrap_generic(inner, "Option")
                if item is not None:
                    return f"Option<Result<{item},{error}>>"
        self.no_method(name, rt, e.span)
