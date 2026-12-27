# ═══════════════════════════════════════════════════════════════════════
# rustinpeace runtime (embedded; this is what "blazingly slow" looks like)
# ═══════════════════════════════════════════════════════════════════════
import sys as _rp_sys
import struct as _rp_struct
import copy as _rp_copy
import os as _rp_os
import math as _rp_math
import itertools as _rp_itertools
import functools as _rp_functools
import io as _rp_io


def _rp_init_stdio():
    # Rust's text I/O uses UTF-8, including when redirected to a pipe on
    # Windows. Only configure streams for a standalone program, never on import.
    for stream in (_rp_sys.stdin, _rp_sys.stdout, _rp_sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", newline="\n")


@_rp_functools.total_ordering
class _RpDescending:
    __slots__ = ("key",)

    def __init__(self, key):
        self.key = key

    def __eq__(self, other):
        return self.key == other.key

    def __lt__(self, other):
        return self.key > other.key


def _rp_order_key(value):
    """Rust lexicographic order, including Option, Result and derived records."""
    if value is None:
        return (0,)
    if isinstance(value, (tuple, list)):
        return tuple(_rp_order_key(v) for v in value)
    if getattr(type(value), "_rp_reverse_order", False):
        return _RpDescending(_rp_order_key(value.f0))
    rank = getattr(type(value), "_rp_rank", None)
    if rank is not None:
        return (rank, *(_rp_order_key(getattr(value, slot)) for slot in type(value).__slots__))
    if isinstance(value, _RpBTreeMap):
        return tuple((_rp_order_key(k), _rp_order_key(v)) for k, v in value.items())
    return value


def _rp_compare(left, right, variants, partial):
    a, b = _rp_order_key(left), _rp_order_key(right)
    if a < b:
        result = variants[0]()
    elif a > b:
        result = variants[2]()
    elif a == b:
        result = variants[1]()
    else:
        return None  # NaN and other unordered pairs
    return _RpSome(result) if partial else result


def _rp_search(seq, compare):
    # Keep the last candidate in the interval, including equal probes.
    # The callback's evaluation order matters for stateful comparators.
    start, size = 0, len(seq)
    if size == 0:
        return _RpErr(0)
    while size > 1:
        half = size // 2
        mid = start + half
        if compare(seq[mid]) <= 0:
            start = mid
        size -= half
    result = compare(seq[start])
    if result == 0:
        return _RpOk(start)
    return _RpErr(start + int(result < 0))


def _rp_binary_search(seq, needle, key=None):
    target = _rp_order_key(needle)

    def compare(item):
        actual = _rp_order_key(key(item) if key else item)
        return (actual > target) - (actual < target)

    return _rp_search(seq, compare)


def _rp_binary_search_by(seq, fn):
    return _rp_search(seq, lambda item: fn(item)._rp_discriminant)


def _rp_partition_point(seq, predicate):
    return _rp_search(seq, lambda x: -1 if predicate(x) else 1).value


def _rp_is_sorted(seq, key=None, compare=None):
    if not seq:
        return True
    previous = seq[0]
    if key:
        previous = key(previous)
    for i in range(1, len(seq)):
        current = key(seq[i]) if key else seq[i]
        ordered = (compare(previous, current) if compare else
                   _rp_order_key(previous) <= _rp_order_key(current))
        if not ordered:
            return False
        previous = current
    return True


def _rp_order_then(order, fallback, lazy):
    if order._rp_discriminant:
        return order
    return fallback() if lazy else fallback


def _rp_order_reverse(order, variants):
    return variants[1 - order._rp_discriminant]()


def _rp_sort_by(seq, compare):
    seq.sort(key=_rp_functools.cmp_to_key(lambda a, b: compare(a, b)._rp_discriminant))


def _rp_min_max(left, right, maximum):
    # std::cmp::max returns the last equal value, min the first.
    return right if (_rp_order_key(right) >= _rp_order_key(left)) == maximum else left


def _rp_sort(seq, key=None):
    seq.sort(key=_rp_order_key if key is None else lambda x: _rp_order_key(key(x)))


class _RpListKey(list):
    """Owned Rust vector or array used as a key. Only shared access is exposed."""
    def __hash__(self):
        return hash(tuple(_rp_key(v) for v in self))


def _rp_key(value):
    if isinstance(value, list) and not isinstance(value, _RpListKey):
        return _RpListKey(value)
    if isinstance(value, tuple):
        return tuple(_rp_key(v) for v in value)
    return value


def _rp_record_hash(value):
    return hash((type(value), *(_rp_key(getattr(value, k)) for k in type(value).__slots__)))


class _RpSome:
    _rp_rank = 1
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return type(self) is type(other) and self.value == other.value

    def __hash__(self):
        return hash((type(self), _rp_key(self.value)))

    def __repr__(self):
        return "Some(" + _rp_debug(self.value) + ")"


class _RpOk:
    _rp_rank = 0
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return type(self) is type(other) and self.value == other.value

    def __hash__(self):
        return hash((type(self), _rp_key(self.value)))

    def __repr__(self):
        return "Ok(" + _rp_debug(self.value) + ")"


class _RpErr:
    _rp_rank = 1
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return type(self) is type(other) and self.value == other.value

    def __hash__(self):
        return hash((type(self), _rp_key(self.value)))

    def __repr__(self):
        return "Err(" + _rp_debug(self.value) + ")"


def _rp_escape_char(s, for_str=False):
    if s == "\\":
        return "\\\\"
    if s == "\n":
        return "\\n"
    if s == "\r":
        return "\\r"
    if s == "\t":
        return "\\t"
    if s == "\0":
        return "\\0"
    if for_str and s == '"':
        return '\\"'
    if not for_str and s == "'":
        return "\\'"
    o = ord(s)
    if not s.isprintable():
        return f"\\u{{{o:x}}}"
    return s


class _RpChar(str):
    """A single Rust char: behaves like a Python str everywhere except Debug."""

    def __repr__(self):
        s = str(self)
        if len(s) == 1:
            return "'" + _rp_escape_char(s, for_str=False) + "'"
        return "'" + "".join(_rp_escape_char(c, for_str=False) for c in s) + "'"


def _rp_debug(val):
    custom = getattr(val, "_rp_format_debug", None)
    if custom is not None:
        return custom()
    if isinstance(val, float):
        return _rp_float_text(val, kind="?")
    if val is True:
        return "true"
    if val is False:
        return "false"
    if isinstance(val, (_RpChar, _RpParseError)):
        return repr(val)
    if isinstance(val, str):
        return '"' + "".join(_rp_escape_char(c, for_str=True) for c in val) + '"'
    if isinstance(val, list):
        return "[" + ", ".join(_rp_debug(x) for x in val) + "]"
    if isinstance(val, tuple):
        inner = ", ".join(_rp_debug(x) for x in val)
        return "(" + inner + ("," if len(val) == 1 else "") + ")"
    if isinstance(val, dict):
        return "{" + ", ".join(f"{_rp_debug(k)}: {_rp_debug(v)}" for k, v in val.items()) + "}"
    if isinstance(val, set):
        return "{" + ", ".join(_rp_debug(x) for x in val) + "}"
    if isinstance(val, (_RpMapRef, _RpAttrRef, _RpTupleRef)):
        return _rp_debug(val[0])
    if isinstance(val, (_RpSome, _RpOk, _RpErr)):
        return repr(val)
    return repr(val)


def _rp_float_text(val, ty="f64", kind="", precision=None):
    """Shortest round-trippable decimal, with Rust's exponent conventions."""
    if not _rp_math.isfinite(val):
        return "NaN" if _rp_math.isnan(val) else str(val)
    if kind in ("e", "E"):
        if precision is None:
            from decimal import Decimal
            decimal = Decimal(_rp_float_text(val, ty))
            exponent = decimal.adjusted() if decimal else 0
            mantissa = format(decimal.scaleb(-exponent).normalize(), "f")
        else:
            mantissa, exponent = format(val, f".{precision}e").split("e")
        return mantissa + kind + str(int(exponent))
    if precision is not None:
        return format(val, f".{precision}f")
    if ty == "f32":
        for digits in range(1, 10):
            text = format(val, f".{digits}g")
            if _rp_f32(float(text)) == val:
                val = float(text)
                break
    if kind == "?":
        text = repr(val)
        if "e" in text:
            mantissa, exponent = text.split("e")
            return mantissa + "e" + str(int(exponent))
        return text
    return _rp_f64_str(val)


def _rp_debug_detail(val, kind="?", ty="", pretty=False, level=0):
    """Rust Debug, with nested alternate output indented four spaces."""
    children = ty if isinstance(ty, tuple) else ()

    def nested(item, index=0):
        item_ty = children[index] if index < len(children) else ""
        return _rp_debug_detail(item, kind, item_ty, pretty, level + 1)

    def join(left, items, right, singleton=False):
        if not items:
            return left + right
        if pretty:
            pad = "\n" + "    " * level
            return left + "".join(pad + "    " + x + "," for x in items) + pad + right
        return left + ", ".join(items) + ("," if singleton else "") + right

    if val is None and ty == "()":
        return "()"
    if isinstance(val, (_RpMapRef, _RpAttrRef, _RpTupleRef)):
        return _rp_debug_detail(val[0], kind, ty, pretty, level)
    if type(val) is int and kind in ("x?", "X?"):
        bits = _rp_int_bits_signed(ty)[0]
        return format(val % (1 << bits), ("#" if pretty else "") + kind[0])
    if isinstance(val, float):
        return _rp_float_text(val, ty, "?")
    if isinstance(val, (_RpSome, _RpOk, _RpErr)):
        name = {_RpSome: "Some", _RpOk: "Ok", _RpErr: "Err"}[type(val)]
        return join(name + "(", [nested(val.value, int(isinstance(val, _RpErr)))], ")")
    if isinstance(val, list):
        return join("[", [nested(v) for v in val], "]")
    if isinstance(val, tuple):
        return join("(", [nested(v, i) for i, v in enumerate(val)], ")", len(val) == 1)
    if isinstance(val, dict):
        return join("{", [nested(k) + ": " + nested(v, 1) for k, v in val.items()], "}")
    if isinstance(val, set):
        return join("{", [nested(v) for v in val], "}")
    custom = getattr(val, "_rp_format_debug", None)
    if custom is not None:
        return custom(alt=pretty)
    shape = getattr(type(val), "_rp_shape", None)
    if shape:
        name, labels = shape
        values = [nested(getattr(val, slot)) for slot in val.__slots__]
        if not values:
            return name
        if labels is None:
            return join(name + "(", values, ")")
        fields = [k + ": " + v for k, v in zip(labels, values)]
        return join(name + " {" if pretty else name + " { ", fields, "}" if pretty else " }")
    return _rp_debug(val)


class _RpFormatter:
    """A single fmt::Formatter invocation writing into a private buffer."""
    def __init__(self, fill=" ", align="", sign="", alt=False, zero=False, width=None, precision=None):
        self.parts = []
        self._fill = fill
        self._align = align
        self._sign = sign
        self._alt = alt
        self._zero = zero
        self._width = width
        self._precision = precision

    def write(self, text):
        self.parts.append(text)

    def write_str(self, text):
        self.write(text)
        return _RpOk(None)

    write_char = write_str

    def pad(self, text):
        value = _rp_render((text,), 0, "", "str", fill=self._fill, align=self._align,
                           width=self._width, precision=self._precision)
        return self.write_str(value)

    def fill(self):
        return _RpChar(self._fill)

    def alternate(self):
        return self._alt

    def sign_plus(self):
        return self._sign == "+"

    def sign_minus(self):
        return self._sign == "-"

    def sign_aware_zero_pad(self):
        return self._zero

    def width(self):
        return _RpSome(self._width) if self._width is not None else None

    def precision(self):
        return _RpSome(self._precision) if self._precision is not None else None


def _rp_custom_format(method):
    def render(value, *args, **options):
        formatter = _RpFormatter(*args, **options)
        result = method(value, formatter)
        if isinstance(result, _RpErr):
            _rp_panic("a formatting trait implementation returned an error", None)
        return "".join(formatter.parts)
    return render


def _rp_render(args, index, kind, ty, fill=" ", align="", sign="", alt=False,
               zero=False, width=None, precision=None):
    value = args[index]
    if isinstance(width, tuple):
        width = args[width[0]]
    if isinstance(precision, tuple):
        precision = args[precision[0]]
    if (width or 0) > 65535 or (precision or 0) > 65535:
        _rp_panic("Formatting argument out of range", None)
    custom = getattr(value, "_rp_format_debug" if kind.endswith("?") else "_rp_format_display", None)
    if custom is not None:
        return custom(fill, align, sign, alt, zero, width, precision)
    numeric = type(value) in (int, float)
    prefix = ""
    if kind.endswith("?") and not numeric:
        if isinstance(value, (str, tuple, list, dict, set)) or getattr(type(value), "_rp_shape", None):
            return _rp_debug_detail(value, kind, ty, alt)
        text = _rp_debug_detail(value, kind, ty, alt)
    elif numeric:
        if kind in ("x", "X", "o", "b", "x?", "X?"):
            radix = kind[0]
            unsigned = value % (1 << _rp_int_bits_signed(ty)[0])
            text = format(unsigned, radix)
            if alt:
                prefix = "0" + radix.lower()
        elif isinstance(value, float) or kind in ("e", "E"):
            text = _rp_float_text(value, ty, kind, precision)
        else:
            text = str(value)
        if text.startswith("-"):
            prefix, text = "-", text[1:]
        elif sign == "+" and text != "NaN":
            prefix = "+" + prefix
        if zero:
            fill, align = "0", ">"
    else:
        text = _rp_fmt_one(value, "")
        if precision is not None:
            text = text[:precision]
    extra = max((width or 0) - len(prefix) - len(text), 0)
    if numeric and zero:
        return prefix + fill * extra + text
    align = align or (">" if numeric else "<")
    before = extra if align == ">" else (extra // 2 if align == "^" else 0)
    return fill * before + prefix + text + fill * (extra - before)


def _rp_fmt(fmt, args):
    if isinstance(fmt, tuple):
        return "".join(p if isinstance(p, str) else _rp_render(args, *p) for p in fmt)
    # Direct runtime calls can also use ordinary sequential format strings.
    out = []
    it = iter(args)
    i = 0
    n = len(fmt)
    while i < n:
        c = fmt[i]
        if c == "{":
            if i + 1 < n and fmt[i + 1] == "{":
                out.append("{")
                i += 2
                continue
            j = fmt.find("}", i)
            if j == -1:
                out.append(fmt[i:])
                break
            spec = fmt[i + 1:j]
            val = next(it, None)
            out.append(_rp_fmt_one(val, spec))
            i = j + 1
        elif c == "}":
            if i + 1 < n and fmt[i + 1] == "}":
                out.append("}")
                i += 2
                continue
            out.append("}")
            i += 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _rp_f64_str(x):
    """Rust's Display for f64: shortest decimal, no exponent, no trailing `.0`."""
    if x != x:
        return "NaN"
    if x == float("inf"):
        return "inf"
    if x == float("-inf"):
        return "-inf"
    s = repr(x)
    if "e" in s or "E" in s:
        from decimal import Decimal
        s = format(Decimal(s), "f")
    if s.endswith(".0"):
        s = s[:-2]
    return s


def _rp_fmt_one(val, spec):
    if spec.startswith(":"):
        spec = spec[1:]
    if spec == "":
        if val is True:
            return "true"
        if val is False:
            return "false"
        if isinstance(val, float):
            return _rp_f64_str(val)
        return str(val)
    if spec == "?":
        return _rp_debug(val)
    if spec.startswith("."):
        return format(val, spec + ("" if spec[-1] in "feg" else "f"))
    if isinstance(val, float):
        return _rp_f64_str(val)
    return str(val)


def _rp_print(fmt, *args):
    _rp_sys.stdout.write(_rp_fmt(fmt, args))


def _rp_println(fmt, *args):
    _rp_sys.stdout.write(_rp_fmt(fmt, args) + "\n")


def _rp_println_raw():
    _rp_sys.stdout.write("\n")


def _rp_eprint(fmt, *args):
    _rp_sys.stderr.write(_rp_fmt(fmt, args))


def _rp_eprintln(fmt, *args):
    _rp_sys.stderr.write(_rp_fmt(fmt, args) + "\n")


def _rp_eprintln_raw():
    _rp_sys.stderr.write("\n")


def _rp_format(fmt, *args):
    return _rp_fmt(fmt, args)


def _rp_to_string(x):
    return _rp_fmt_one(x, "")


def _rp_clone(x):
    if isinstance(x, _RpIterBase) or hasattr(x, "__next__"):
        return _rp_iter_clone(x)
    return _rp_copy.deepcopy(x)


def _rp_cp(x):
    """Copy a value of a `Copy` type; non-Copy values pass through untouched."""
    cls = type(x)
    if getattr(cls, "_rp_copy", False):
        new = cls.__new__(cls)
        for slot in cls.__slots__:
            setattr(new, slot, _rp_cp(getattr(x, slot)))
        return new
    if isinstance(x, list):
        return [_rp_cp(e) for e in x]
    if isinstance(x, tuple):
        return tuple(_rp_cp(e) for e in x)
    if isinstance(x, _RpSome):
        return _RpSome(_rp_cp(x.value))
    if isinstance(x, _RpOk):
        return _RpOk(_rp_cp(x.value))
    if isinstance(x, _RpErr):
        return _RpErr(_rp_cp(x.value))
    return x


def _rp_discard(value):
    """Evaluate and discard a value with no observable destructor."""
    return None


def _rp_vec_pop(v):
    if v:
        return _RpSome(v.pop())
    return None


def _rp_unwrap(x, loc=None):
    if isinstance(x, (_RpSome, _RpOk)):
        return x.value
    if x is None:
        _rp_panic("called `Option::unwrap()` on a `None` value", loc)
    if isinstance(x, _RpErr):
        _rp_panic("called `Result::unwrap()` on an `Err` value: " + _rp_debug(x.value), loc)
    return x


def _rp_expect(x, msg, loc=None):
    if isinstance(x, (_RpSome, _RpOk)):
        return x.value
    if isinstance(x, _RpErr):
        _rp_panic(str(msg) + ": " + _rp_debug(x.value), loc)
    _rp_panic(msg, loc)


def _rp_unwrap_or(x, default):
    if isinstance(x, (_RpSome, _RpOk)):
        return x.value
    return default


def _rp_terminate(result):
    """Report the value returned by main or a test using Rust's exit convention."""
    while isinstance(result, _RpOk):
        result = result.value
    if isinstance(result, _RpErr):
        _rp_sys.stderr.write("Error: " + _rp_debug(result.value) + "\n")
        raise SystemExit(1)


class _RpPanic(SystemExit):
    def __init__(self, message):
        super().__init__(101)
        self.message = str(message)


def _rp_panic(msg, loc=None):
    where = loc or "<runtime>"
    _rp_sys.stderr.write("thread 'main' panicked at " + where + ":\n" + str(msg) + "\n")
    if _rp_os.environ.get("RUST_BACKTRACE", "0") not in ("", "0"):
        _rp_sys.stderr.write("stack backtrace:\n")
        _rp_sys.stderr.write("   0: rust_begin_unwind\n")
        _rp_sys.stderr.write("   1: core::panicking::panic_fmt\n")
        _rp_sys.stderr.write("   2: " + where + "\n")
        _rp_sys.stderr.write("note: Some details are omitted, run with `RUST_BACKTRACE=full` for a verbose backtrace.\n")
    else:
        _rp_sys.stderr.write("note: run with `RUST_BACKTRACE=1` environment variable to display a backtrace\n")
    raise _RpPanic(msg)


def _rp_assert(cond, msg, loc=None):
    if not cond:
        _rp_panic("assertion failed" + (": " + str(msg) if msg is not None else ""), loc)


def _rp_assert_eq(left, right, msg, loc=None):
    if left == right:
        return
    detail = ("assertion `left == right` failed\n  left: " + _rp_debug(left)
              + "\n right: " + _rp_debug(right))
    if msg is not None:
        detail = str(msg) + "\n" + detail
    _rp_panic(detail, loc)


def _rp_assert_ne(left, right, msg, loc=None):
    if left != right:
        return
    detail = ("assertion `left != right` failed\n  left: " + _rp_debug(left)
              + "\n right: " + _rp_debug(right))
    if msg is not None:
        detail = str(msg) + "\n" + detail
    _rp_panic(detail, loc)


_RP_OVERFLOW = _rp_os.environ.get("RUSTINPEACE_RELEASE", "0") in ("", "0")


def _rp_wrap_i64(x):
    return ((x + (1 << 63)) % (1 << 64)) - (1 << 63)


def _rp_wrap_int(v, bits=64, signed=True):
    mask = (1 << bits) - 1
    u = int(v) & mask
    if signed and u >= (1 << (bits - 1)):
        return u - (1 << bits)
    return u


def _rp_sat_int(v, bits=64, signed=True):
    if signed:
        lo = -(1 << (bits - 1))
        hi = (1 << (bits - 1)) - 1
    else:
        lo = 0
        hi = (1 << bits) - 1
    iv = int(v)
    if iv < lo:
        return lo
    if iv > hi:
        return hi
    return iv


_RP_INT_LAYOUT = {
    "i8": (8, True), "i16": (16, True), "i32": (32, True),
    "i64": (64, True), "i128": (128, True), "isize": (64, True),
    "u8": (8, False), "u16": (16, False), "u32": (32, False),
    "u64": (64, False), "u128": (128, False), "usize": (64, False),
}
_RP_INT_LIMS = {}


def _rp_int_bits_signed(spec):
    return _RP_INT_LAYOUT.get(spec, (64, True))


def _rp_int_lims(bits, signed):
    key = (bits, signed)
    lims = _RP_INT_LIMS.get(key)
    if lims is None:
        if signed:
            lims = (-(1 << (bits - 1)), (1 << (bits - 1)) - 1)
        else:
            lims = (0, (1 << bits) - 1)
        _RP_INT_LIMS[key] = lims
    return lims


def _rp_iadd_w(a, b, bits, signed, loc=None):
    r = a + b
    if not _RP_OVERFLOW:
        return _rp_wrap_int(r, bits, signed)
    lo, hi = _rp_int_lims(bits, signed)
    if r < lo or r > hi:
        _rp_panic("attempt to add with overflow", loc)
    return r


def _rp_isub_w(a, b, bits, signed, loc=None):
    r = a - b
    if not _RP_OVERFLOW:
        return _rp_wrap_int(r, bits, signed)
    lo, hi = _rp_int_lims(bits, signed)
    if r < lo or r > hi:
        _rp_panic("attempt to subtract with overflow", loc)
    return r


def _rp_imul_w(a, b, bits, signed, loc=None):
    r = a * b
    if not _RP_OVERFLOW:
        return _rp_wrap_int(r, bits, signed)
    lo, hi = _rp_int_lims(bits, signed)
    if r < lo or r > hi:
        _rp_panic("attempt to multiply with overflow", loc)
    return r


def _rp_ineg_w(a, bits, signed, loc=None):
    r = -a
    if not _RP_OVERFLOW:
        return _rp_wrap_int(r, bits, signed)
    lo, hi = _rp_int_lims(bits, signed)
    if r < lo or r > hi:
        _rp_panic("attempt to negate with overflow", loc)
    return r


def _rp_inot_w(a, bits, signed):
    return _rp_wrap_int(~a, bits, signed)


def _rp_shl(a, b, bits, signed, loc=None):
    if b < 0 or b >= bits:
        if _RP_OVERFLOW:
            _rp_panic("attempt to shift left with overflow", loc)
        b &= bits - 1
    return _rp_wrap_int(a << b, bits, signed)


def _rp_shr(a, b, bits, signed, loc=None):
    if b < 0 or b >= bits:
        if _RP_OVERFLOW:
            _rp_panic("attempt to shift right with overflow", loc)
        b &= bits - 1
    if signed:
        return a >> b
    return (a & ((1 << bits) - 1)) >> b


def _rp_idiv_w(a, b, bits, signed, loc=None):
    if b == 0:
        _rp_panic("attempt to divide by zero", loc)
    lo, _hi = _rp_int_lims(bits, signed)
    if signed and a == lo and b == -1:
        _rp_panic("attempt to divide with overflow", loc)
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _rp_imod_w(a, b, bits, signed, loc=None):
    if b == 0:
        _rp_panic("attempt to calculate the remainder with a divisor of zero", loc)
    lo, _hi = _rp_int_lims(bits, signed)
    if signed and a == lo and b == -1:
        _rp_panic("attempt to calculate the remainder with overflow", loc)
    return a - _rp_idiv_w(a, b, bits, signed, loc) * b


def _rp_checked_int(a, b, bits, signed, op):
    lo, hi = _rp_int_lims(bits, signed)
    if op == "add":
        r = a + b
    elif op == "sub":
        r = a - b
    elif op == "mul":
        r = a * b
    elif op == "div":
        if b == 0:
            return None
        if signed and a == lo and b == -1:
            return None
        q = abs(a) // abs(b)
        r = -q if (a < 0) != (b < 0) else q
    elif op == "rem":
        if b == 0:
            return None
        if signed and a == lo and b == -1:
            return None
        q = abs(a) // abs(b)
        q = -q if (a < 0) != (b < 0) else q
        r = a - q * b
    elif op == "neg":
        r = -a
    else:
        r = 0
    if r < lo or r > hi:
        return None
    return _RpSome(r)


def _rp_overflowing_int(a, b, bits, signed, op):
    lo, hi = _rp_int_lims(bits, signed)
    if op == "add":
        r = a + b
    elif op == "sub":
        r = a - b
    elif op == "mul":
        r = a * b
    elif op == "div":
        if b == 0:
            _rp_panic("attempt to divide by zero", None)
        if signed and a == lo and b == -1:
            return (lo, True)
        q = abs(a) // abs(b)
        r = -q if (a < 0) != (b < 0) else q
        return (r, False)
    elif op == "rem":
        if b == 0:
            _rp_panic("attempt to calculate the remainder with a divisor of zero", None)
        if signed and a == lo and b == -1:
            return (0, True)
        q = abs(a) // abs(b)
        q = -q if (a < 0) != (b < 0) else q
        return (a - q * b, False)
    elif op == "neg":
        r = -a
    else:
        r = 0
    return (_rp_wrap_int(r, bits, signed), r < lo or r > hi)


def _rp_saturating_int(a, b, bits, signed, op):
    if op == "add":
        r = a + b
    elif op == "sub":
        r = a - b
    elif op == "mul":
        r = a * b
    elif op == "neg":
        r = -a
    else:
        r = 0
    return _rp_sat_int(r, bits, signed)


def _rp_f32(x):
    # Round a Python float (f64) to IEEE-754 single precision.
    try:
        return _rp_struct.unpack("f", _rp_struct.pack("f", float(x)))[0]
    except (OverflowError, ValueError):
        return float("inf") if x > 0 else float("-inf")


def _rp_u32_to_char(v):
    if v < 0 or v > 0x10FFFF or (0xD800 <= v <= 0xDFFF):
        _rp_panic("invalid unicode scalar value", None)
    return _RpChar(chr(v))


def _rp_iadd(a, b, loc=None):
    r = a + b
    if not _RP_OVERFLOW:
        return _rp_wrap_i64(r)
    if r > (1 << 63) - 1 or r < -(1 << 63):
        _rp_panic("attempt to add with overflow", loc)
    return r


def _rp_isub(a, b, loc=None):
    r = a - b
    if not _RP_OVERFLOW:
        return _rp_wrap_i64(r)
    if r > (1 << 63) - 1 or r < -(1 << 63):
        _rp_panic("attempt to subtract with overflow", loc)
    return r


def _rp_imul(a, b, loc=None):
    r = a * b
    if not _RP_OVERFLOW:
        return _rp_wrap_i64(r)
    if r > (1 << 63) - 1 or r < -(1 << 63):
        _rp_panic("attempt to multiply with overflow", loc)
    return r


def _rp_ineg(a, loc=None):
    r = -a
    if not _RP_OVERFLOW:
        return _rp_wrap_i64(r)
    if r > (1 << 63) - 1 or r < -(1 << 63):
        _rp_panic("attempt to negate with overflow", loc)
    return r


def _rp_f2i(x, bits=64, signed=True):
    # Rust's float-to-int `as` cast: truncate toward zero, saturating, NaN -> 0.
    if x != x:
        return 0
    lo, hi = _rp_int_lims(bits, signed)
    upper = float(1 << bits) if not signed else float(1 << (bits - 1))
    if x >= upper:
        return hi
    if x <= float(lo):
        return lo
    return int(x)


def _rp_idiv(a, b, loc=None):
    if b == 0:
        _rp_panic("attempt to divide by zero", loc)
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _rp_imod(a, b, loc=None):
    if b == 0:
        _rp_panic("attempt to calculate the remainder with a divisor of zero", loc)
    return a - _rp_idiv(a, b, loc) * b


def _rp_fdiv(a, b):
    if b == 0.0:
        if a == 0.0 or a != a:
            return float("nan")
        neg = (_rp_math.copysign(1.0, a) < 0.0) != (_rp_math.copysign(1.0, b) < 0.0)
        return float("-inf") if neg else float("inf")
    return a / b


def _rp_fmod(a, b):
    if b == 0.0 or _rp_math.isinf(a):
        return float("nan")
    return _rp_math.fmod(a, b)


def _rp_contains(haystack, needle):
    return (_rp_to_string(needle) if isinstance(haystack, str) else needle) in haystack


def _rp_split(s, sep, loc=None):
    sep = _rp_to_string(sep)
    if sep == "":
        _rp_panic("cannot split by an empty separator in this compiler", loc)
    return _RpListIter(s.split(sep))


def _rp_string_push(slot, suffix):
    slot[0] += suffix


def _rp_string_pop(slot):
    text = slot[0]
    if not text:
        return None
    slot[0] = text[:-1]
    return _RpSome(_RpChar(text[-1]))


def _rp_string_clear(slot):
    slot[0] = ""


def _rp_lines(text):
    start = 0
    while start < len(text):
        stop = text.find("\n", start)
        if stop == -1:
            yield text[start:]
            break
        end = stop - 1 if stop > start and text[stop - 1] == "\r" else stop
        yield text[start:end]
        start = stop + 1


def _rp_words(text, ascii_only=False):
    start = None
    for i, ch in enumerate(text):
        white = ch in " \t\r\n\f" if ascii_only else (ch.isspace() and not "\x1c" <= ch <= "\x1f")
        if not white and start is None:
            start = i
        elif white and start is not None:
            yield text[start:i]
            start = None
    if start is not None:
        yield text[start:]


def _rp_split_once(text, pat, reverse):
    pat = str(pat)
    i = text.rfind(pat) if reverse else text.find(pat)
    if i < 0:
        return None
    return _RpSome((text[:i], text[i + len(pat):]))


def _rp_strip(text, pat, suffix):
    if suffix:
        return _RpSome(text[:len(text) - len(pat)]) if text.endswith(pat) else None
    return _RpSome(text[len(pat):]) if text.startswith(pat) else None


class _RpParseError(str):
    """Keep the Display message and Rust's distinct Debug representation."""
    def __new__(cls, message, name, kind=None):
        value = super().__new__(cls, message)
        value.name = name
        value.kind = kind
        return value

    def __repr__(self):
        if self.kind is None:
            return self.name
        return self.name + " { kind: " + self.kind + " }"

    def __reduce__(self):
        return type(self), (str(self), self.name, self.kind)


def _rp_parse_scalar(text, ty):
    if ty == "String":
        return _RpOk(text)
    if ty == "bool":
        if text in ("true", "false"):
            return _RpOk(text == "true")
        return _RpErr(_RpParseError("provided string was not `true` or `false`", "ParseBoolError"))
    if ty == "char":
        if len(text) == 1:
            return _RpOk(_RpChar(text))
        kind = "TooManyChars" if text else "EmptyString"
        msg = "too many characters in string" if text else "cannot parse char from empty string"
        return _RpErr(_RpParseError(msg, "ParseCharError", kind))
    try:
        if not text.isascii() or "_" in text or text.strip() != text:
            raise ValueError
        value = float(text)
        if ty == "f32":
            try:
                value = _rp_struct.unpack("!f", _rp_struct.pack("!f", value))[0]
            except OverflowError:
                value = _rp_math.copysign(float("inf"), value)
        return _RpOk(value)
    except ValueError:
        kind = "Invalid" if text else "Empty"
        msg = "invalid float literal" if text else "cannot parse float from empty string"
        return _RpErr(_RpParseError(msg, "ParseFloatError", kind))


def _rp_parse_int(s, bits=64, signed=True):
    t = _rp_to_string(s)
    if t == "":
        return _RpErr(_RpParseError("cannot parse integer from empty string", "ParseIntError", "Empty"))
    neg = False
    if t.startswith("-"):
        if not signed:
            return _RpErr(_RpParseError("invalid digit found in string", "ParseIntError", "InvalidDigit"))
        neg = True
        body = t[1:]
    elif t.startswith("+"):
        body = t[1:]
    else:
        body = t
    if body == "" or not (body.isascii() and body.isdigit()):
        return _RpErr(_RpParseError("invalid digit found in string", "ParseIntError", "InvalidDigit"))
    try:
        val = -int(body) if neg else int(body)
    except ValueError:
        return _RpErr(_RpParseError("number too large to fit in target type", "ParseIntError", "PosOverflow"))
    if signed:
        lo = -(1 << (bits - 1))
        hi = (1 << (bits - 1)) - 1
    else:
        lo = 0
        hi = (1 << bits) - 1
    if val < lo:
        return _RpErr(_RpParseError("number too small to fit in target type", "ParseIntError", "NegOverflow"))
    if val > hi:
        return _RpErr(_RpParseError("number too large to fit in target type", "ParseIntError", "PosOverflow"))
    return _RpOk(val)


def _rp_parse_i64(s):
    return _rp_parse_int(s, 64, True)


# iterator adapters: lazy stateful iterators (Rust's Iterator model)
class _RpIterBase:
    __slots__ = ()

    def __iter__(self):
        return self

    def __next__(self):
        raise StopIteration


class _RpListIter(_RpIterBase):
    __slots__ = ("_seq", "_i")

    def __init__(self, seq):
        self._seq = seq if isinstance(seq, (list, tuple)) else list(seq)
        self._i = 0

    def __next__(self):
        if self._i >= len(self._seq):
            raise StopIteration
        v = self._seq[self._i]
        self._i += 1
        return v


def _rp_iter_clone(it):
    if isinstance(it, _RpListIter):
        new = _RpListIter.__new__(_RpListIter)
        new._seq = it._seq
        new._i = it._i
        return new
    try:
        return _rp_copy.deepcopy(it)
    except TypeError:
        _rp_panic("this iterator cannot be cloned", None)


class _RpArgsOs:
    __slots__ = ("_args",)

    def __init__(self, args):
        self._args = list(args)


def _rp_args_os():
    # like Rust's args_os(): index 0 is the program name, 1.. are user arguments
    return _RpArgsOs(_rp_sys.argv)


def _rp_nth(it, i, loc=None):
    if isinstance(it, _RpArgsOs):
        if 0 <= i < len(it._args):
            return _RpSome(it._args[i])
        return None
    if i < 0:
        return None
    if isinstance(it, _RpIterBase) or hasattr(it, "__next__"):
        for _ in range(i):
            try:
                next(it)
            except StopIteration:
                return None
        try:
            return _RpSome(next(it))
        except StopIteration:
            return None
    raise TypeError("nth requires an iterator or std::env::args_os()")


def _rp_into_string(x):
    return _RpOk(x)


def _rp_value_view(value, mut_ok, mut_err):
    if value is None:
        return None
    boxed = mut_err if isinstance(value, _RpErr) else mut_ok
    return type(value)(_RpAttrRef(value, "value") if boxed else value.value)


def _rp_replace_temporary(slot, new, drop):
    # The old payload leaves with the caller. The temporary owns the replacement.
    drop(new)
    return slot[0]


def _rp_option_insert(slot, value, lazy, boxed, drop):
    if slot[0] is None:
        slot[0] = _RpSome(value() if lazy else value)
    elif not lazy and drop:
        drop(value)
    return _RpAttrRef(slot[0], "value") if boxed else slot[0].value


def _rp_value_map(value, f, error=False, flatten=False):
    if (isinstance(value, _RpErr) if error else isinstance(value, (_RpOk, _RpSome))):
        mapped = f(value.value)
        return mapped if flatten else type(value)(mapped)
    return value


def _rp_value_filter(value, pred, drop):
    if value is None or pred(value.value):
        return value
    if drop:
        drop(value.value)
    return None


def _rp_value_or_else(value, f):
    if value is None:
        return f()
    if isinstance(value, _RpErr):
        return f(value.value)
    return value


def _rp_value_default(value, fallback, lazy, transform, drop_default, drop_error):
    if isinstance(value, (_RpOk, _RpSome)):
        if drop_default:
            drop_default(fallback)
        return value.value if transform is None else transform(value.value)
    if lazy:
        return fallback() if value is None else fallback(value.value)
    if drop_error and isinstance(value, _RpErr):
        drop_error(value.value)
    return fallback


def _rp_unwrap_default(value, make_default, drop_error):
    if isinstance(value, (_RpSome, _RpOk)):
        return value.value
    if drop_error and isinstance(value, _RpErr):
        drop_error(value.value)
    return make_default()


def _rp_result_part(value, want_error, drop):
    if isinstance(value, _RpErr) == want_error:
        return _RpSome(value.value)
    if drop:
        drop(value.value)
    return None


def _rp_value_predicate(value, pred, op, drop_other):
    match = isinstance(value, _RpErr) if op == "is_err_and" else isinstance(value, (_RpSome, _RpOk))
    if match:
        return pred(value.value)
    if value is not None and drop_other:
        drop_other(value.value)
    return op == "is_none_or"


def _rp_option_zip(a, b, drop_a, drop_b):
    if a is not None and b is not None:
        return _RpSome((a.value, b.value))
    if a is not None and drop_a:
        drop_a(a.value)
    if b is not None and drop_b:
        drop_b(b.value)
    return None


def _rp_transpose(value):
    if value is None:
        return _RpOk(None)
    if isinstance(value, _RpSome):
        if isinstance(value.value, _RpErr):
            return value.value
        return _RpOk(_RpSome(value.value.value))
    if isinstance(value, _RpErr):
        return _RpSome(value)
    return None if value.value is None else _RpSome(_RpOk(value.value.value))


def _rp_unwrap_err(value, msg, loc, drop):
    if isinstance(value, _RpErr):
        return value.value
    if msg is None:
        msg = "called `Result::unwrap_err()` on an `Ok` value"
    try:
        _rp_panic(msg + ": " + _rp_debug(value.value), loc)
    finally:
        if drop:
            drop(value.value)


def _rp_result_ok(r):
    if isinstance(r, _RpOk):
        return _RpSome(r.value)
    return None


def _rp_option_copy(opt, clone, boxed):
    if opt is None:
        return None
    item = opt.value[0] if boxed else opt.value
    return _RpSome(_rp_clone(item) if clone else _rp_cp(item))


def _rp_option_ok_or(opt, err, lazy=False, drop=None):
    if isinstance(opt, _RpSome):
        if not lazy and drop:
            drop(err)
        return _RpOk(opt.value)
    return _RpErr(err() if lazy else err)


def _rp_option_unwrap_or_else(opt, f):
    if isinstance(opt, _RpSome):
        return opt.value
    return f()


def _rp_result_unwrap_or_else(res, f):
    if isinstance(res, _RpOk):
        return res.value
    if isinstance(res, _RpErr):
        return f(res.value)
    return res


def _rp_and_then(opt, f):
    if opt is None:
        return None
    return f(opt.value)


def _rp_fsqrt(x):
    return _rp_math.sqrt(x) if x >= 0 else float("nan")


def _rp_fabs(x):
    return abs(x)


def _rp_fpowi(x, n):
    return x ** int(n)


def _rp_mem_replace(ref_box, new):
    old = ref_box[0]
    ref_box[0] = new
    return old


def _rp_split_at_mut(v, i, loc=None):
    n = len(v)
    if i < 0 or i > n:
        _rp_panic("mid > len", loc)
    return (_RpSlice(v, 0, i), _RpSlice(v, i, n))


class _RpChars(_RpIterBase):
    __slots__ = ("_it",)

    def __init__(self, s):
        self._it = iter(s)

    def __next__(self):
        return _RpChar(next(self._it))


class _RpMap(_RpIterBase):
    __slots__ = ("_it", "_f")

    def __init__(self, it, f):
        self._it = iter(it)
        self._f = f

    def __next__(self):
        return self._f(next(self._it))


class _RpFilter(_RpIterBase):
    __slots__ = ("_it", "_f")

    def __init__(self, it, f):
        self._it = iter(it)
        self._f = f

    def __next__(self):
        while True:
            x = next(self._it)
            if self._f(x):
                return x


class _RpFilterMap(_RpIterBase):
    __slots__ = ("_it", "_f")

    def __init__(self, it, f):
        self._it = iter(it)
        self._f = f

    def __next__(self):
        while True:
            r = self._f(next(self._it))
            if r is not None:
                return r.value


class _RpRange(_RpIterBase):
    __slots__ = ("_cur", "_end", "_incl")

    def __init__(self, start, end, incl):
        self._cur = start
        self._end = end
        self._incl = incl

    def __next__(self):
        if self._end is not None:
            if self._incl:
                if self._cur > self._end:
                    raise StopIteration
            elif self._cur >= self._end:
                raise StopIteration
        v = self._cur
        self._cur = v + 1
        return v


def _rp_range(start, end, incl):
    if start is None:
        start = 0
    return _RpRange(start, end, incl)


class _RpChain(_RpIterBase):
    __slots__ = ("_a", "_b", "_first")

    def __init__(self, a, b):
        self._a = iter(a)
        self._b = iter(b)
        self._first = True

    def __next__(self):
        if self._first:
            try:
                return next(self._a)
            except StopIteration:
                self._first = False
        return next(self._b)


class _RpScan(_RpIterBase):
    __slots__ = ("_it", "_f", "_state", "_done")

    def __init__(self, it, init, f):
        self._it = iter(it)
        self._f = f
        if isinstance(init, tuple):
            self._state = tuple([x] for x in init)
        else:
            self._state = [init]
        self._done = False

    def __next__(self):
        if self._done:
            raise StopIteration
        try:
            x = next(self._it)
        except StopIteration:
            self._done = True
            raise
        r = self._f(self._state, x)
        if r is None:
            self._done = True
            raise StopIteration
        return r.value


class _RpEnumerate(_RpIterBase):
    __slots__ = ("_it", "_i")

    def __init__(self, it):
        self._it = iter(it)
        self._i = 0

    def __next__(self):
        x = next(self._it)
        i = self._i
        self._i = i + 1
        return (i, x)


class _RpTake(_RpIterBase):
    __slots__ = ("_it", "_n")

    def __init__(self, it, n):
        self._it = iter(it)
        self._n = n if n > 0 else 0

    def __next__(self):
        if self._n <= 0:
            raise StopIteration
        self._n -= 1
        return next(self._it)


class _RpSkip(_RpIterBase):
    __slots__ = ("_it", "_n", "_skipped")

    def __init__(self, it, n):
        self._it = iter(it)
        self._n = n if n > 0 else 0
        self._skipped = False

    def __next__(self):
        if not self._skipped:
            self._skipped = True
            for _ in range(self._n):
                try:
                    next(self._it)
                except StopIteration:
                    break
        return next(self._it)


class _RpRev(_RpIterBase):
    __slots__ = ("_it",)

    def __init__(self, it):
        self._it = _rp_reversed_source(it)

    def __next__(self):
        return next(self._it)


def _rp_reversed_source(it):
    # Pull a double-ended source from the back. In particular, rev().take(1)
    # should not evaluate a map closure on every preceding element.
    if isinstance(it, _RpListIter):
        return (it._seq[i] for i in range(len(it._seq) - 1, it._i - 1, -1))
    if isinstance(it, _RpRange) and it._end is not None:
        return reversed(range(it._cur, it._end + int(it._incl)))
    if isinstance(it, (_RpMap, _RpFilter, _RpFilterMap)):
        return type(it)(_rp_reversed_source(it._it), it._f)
    if isinstance(it, _RpChain):
        if not it._first:
            return _rp_reversed_source(it._b)
        return _RpChain(_rp_reversed_source(it._b), _rp_reversed_source(it._a))
    return reversed(list(it))


def _rp_into_iter(x):
    if x is None or isinstance(x, _RpErr):
        return iter(())
    if isinstance(x, (_RpSome, _RpOk)):
        return iter((x.value,))
    if isinstance(x, dict):
        return iter(x.items())
    return iter(x)


def _rp_iter(x):
    if isinstance(x, _RpIterBase):
        return x
    if hasattr(x, "__next__"):
        return x
    return _RpListIter(x)


def _rp_chars(s):
    return _RpChars(_rp_to_string(s))


class _RpOnce(_RpIterBase):
    __slots__ = ("_val", "_done")

    def __init__(self, val):
        self._val = val
        self._done = False

    def __next__(self):
        if self._done:
            raise StopIteration
        self._done = True
        return self._val

    def next(self):
        if self._done:
            return None
        self._done = True
        return _RpSome(self._val)


def _rp_iter_once(x):
    return _RpOnce(x)


def _rp_once(x):
    return _RpOnce(x)


def _rp_chain(a, b):
    return _RpChain(a, _rp_into_iter(b))


def _rp_scan(it, init, f):
    return _RpScan(it, init, f)


def _rp_repeat(s, n):
    if n < 0:
        _rp_panic("repeat count overflows", None)
    return s * int(n)


def _rp_is_ascii_digit(c):
    return "0" <= c <= "9"


def _rp_char_is_alphabetic(c):
    s = str(c)
    return len(s) == 1 and s.isalpha()


def _rp_char_is_alphanumeric(c):
    s = str(c)
    return len(s) == 1 and s.isalnum()


def _rp_char_is_numeric(c):
    s = str(c)
    return len(s) == 1 and s.isnumeric()


def _rp_char_is_uppercase(c):
    s = str(c)
    return len(s) == 1 and s.isupper()


def _rp_char_is_lowercase(c):
    s = str(c)
    return len(s) == 1 and s.islower()


def _rp_char_is_whitespace(c):
    s = str(c)
    return len(s) == 1 and s.isspace()


def _rp_char_is_control(c):
    o = ord(str(c)[0]) if str(c) else 0
    return o < 0x20 or 0x7F <= o <= 0x9F


def _rp_to_digit(c, radix):
    if len(c) != 1:
        return None
    o = ord(c)
    if 48 <= o <= 57:
        d = o - 48
    elif 97 <= o <= 122:
        d = o - 87
    elif 65 <= o <= 90:
        d = o - 55
    else:
        return None
    if d < radix:
        return _RpSome(d)
    return None


def _rp_map(it, f):
    return _RpMap(it, f)


def _rp_filter(it, f):
    return _RpFilter(it, f)


def _rp_filter_map(it, f):
    return _RpFilterMap(it, f)


def _rp_fold(it, init, f):
    acc = init
    for x in it:
        acc = f(acc, x)
    return acc


def _rp_matches(s, pat):
    if not pat:
        return iter(())
    def gen():
        i = 0
        n = len(s)
        m = len(pat)
        while i <= n - m:
            j = s.find(pat, i)
            if j < 0:
                return
            yield s[j:j + m]
            i = j + m
    return gen()


def _rp_enumerate(it):
    return _RpEnumerate(it)


def _rp_sum(it, loc=None):
    total = None
    for x in it:
        if total is None:
            total = x
        elif isinstance(total, float) or isinstance(x, float):
            total = total + x
        else:
            total = _rp_iadd(total, x, loc)
    return 0 if total is None else total


def _rp_reduce_number(it, product, bits, signed, loc):
    result = 1 if product else 0
    if bits == 0:
        result = float(result)
    for x in it:
        if not bits:
            result = result * x if product else result + x
        elif product:
            result = _rp_imul_w(result, x, bits, signed, loc)
        else:
            result = _rp_iadd_w(result, x, bits, signed, loc)
    return result


def _rp_flatten(it, f=None):
    for x in it:
        yield from _rp_into_iter(f(x) if f else x)


def _rp_inspect(it, f):
    for x in it:
        f(x)
        yield x


def _rp_cycle(it):
    # Clone the initial cursor, so adapters execute again on each pass.
    while True:
        yielded = False
        for x in _rp_iter_clone(it):
            yielded = True
            yield x
        if not yielded:
            return


def _rp_step_by(it, n, loc):
    if n <= 0:
        _rp_panic("assertion failed: step != 0", loc)
    return _rp_itertools.islice(it, 0, None, n)


def _rp_iter_find(it, pred):
    for x in it:
        if pred(x):
            return _RpSome(x)
    return None


def _rp_iter_find_map(it, f):
    for x in it:
        result = f(x)
        if result is not None:
            return result
    return None


def _rp_iter_position(it, pred):
    for i, x in enumerate(it):
        if pred(x):
            return _RpSome(i)
    return None


def _rp_iter_reduce(it, f):
    try:
        first = next(it)
    except StopIteration:
        return None
    return _RpSome(_rp_fold(it, first, f))


def _rp_iter_extreme(it, maximum, key=None, compare=None, drop=None):
    # max_by_key keeps the last of equal maxima, min_by_key the first.
    try:
        best = next(it)
    except StopIteration:
        return None
    score = None if compare else _rp_order_key(key(best) if key else best)
    for x in it:
        if compare:
            result = compare(best, x)._rp_discriminant
            replace = result <= 0 if maximum else result > 0
        else:
            candidate = _rp_order_key(key(x) if key else x)
            replace = candidate >= score if maximum else candidate < score
            if replace:
                score = candidate
        if replace:
            best, x = x, best
        if drop:
            drop(x)
    return _RpSome(best)


def _rp_collect(it):
    return list(it)


def _rp_collect_try(it, result, finish, drop):
    items = []
    complete = False
    try:
        for wrapper in it:
            if wrapper is None or isinstance(wrapper, _RpErr):
                return wrapper
            items.append(wrapper.value)
        value = finish(items)
        complete = True
        return _RpOk(value) if result else _RpSome(value)
    finally:
        if not complete and drop is not None:
            for item in items:
                drop(item)


def _rp_collect_string(it):
    return "".join(_rp_to_string(x) for x in it)


class _RpZip(_RpIterBase):
    __slots__ = ("_a", "_b")

    def __init__(self, a, b):
        self._a = iter(a)
        self._b = iter(b)

    def __next__(self):
        return (next(self._a), next(self._b))


def _rp_zip(a, b):
    return _RpZip(a, _rp_into_iter(b))


def _rp_collect_map(it):
    return {_rp_key(k): v for k, v in it}


def _rp_collect_btree(it):
    return _RpBTreeMap(_rp_collect_map(it))


def _rp_collect_set(it):
    return {_rp_key(k) for k in it}


def _rp_set_insert(s, x):
    x = _rp_key(x)
    if x in s:
        return False
    s.add(x)
    return True


def _rp_set_contains(s, x):
    return _rp_key(x) in s


def _rp_iter_all(it, pred):
    for x in it:
        if not pred(x):
            return False
    return True


def _rp_iter_any(it, pred):
    for x in it:
        if pred(x):
            return True
    return False


def _rp_iter_last(it):
    found = False
    last = None
    for x in it:
        found = True
        last = x
    return _RpSome(last) if found else None


def _rp_iter_eq(it1, it2):
    a = iter(it1)
    b = iter(it2)
    sentinel = object()
    while True:
        x = next(a, sentinel)
        y = next(b, sentinel)
        if x is sentinel and y is sentinel:
            return True
        if x is sentinel or y is sentinel or x != y:
            return False


def _rp_iter_for_each(it, f):
    for x in it:
        f(x)


def _rp_vec_insert(v, index, value, loc):
    if index < 0 or index > len(v):
        _rp_panic(f"insertion index (is {index}) should be <= len (is {len(v)})", loc)
    v.insert(index, value)


def _rp_vec_remove(v, index, swap, loc):
    if index < 0 or index >= len(v):
        if swap:
            _rp_panic(f"swap_remove index (is {index}) should be < len (is {len(v)})", loc)
        _rp_panic(f"removal index (is {index}) should be < len (is {len(v)})", loc)
    if swap:
        v[index], v[-1] = v[-1], v[index]
        return v.pop()
    return v.pop(index)


def _rp_vec_truncate(v, n, drop):
    removed = v[n:] if drop else ()
    del v[n:]
    for value in removed:
        drop(value)


def _rp_vec_resize(v, n, default, drop):
    if n <= len(v):
        _rp_vec_truncate(v, n, drop)
        if drop:
            drop(default)
        return
    try:
        for _ in range(n - len(v) - 1):
            v.append(_rp_clone(default))
    except (Exception, _RpPanic):
        if drop:
            drop(default)
        raise
    v.append(default)


def _rp_vec_repeat(value, count, drop):
    # Clone count-1 elements, then move the original. Even a zero-length
    # repetition evaluates and destroys the supplied value.
    values = []
    try:
        _rp_vec_resize(values, count, value, drop)
    except (Exception, _RpPanic):
        if drop:
            for previous in values:
                drop(previous)
        raise
    return values


def _rp_vec_append(dest, source):
    dest.extend(source)
    source.clear()


def _rp_vec_retain(v, predicate, boxed, drop):
    # Compact in one pass. If the predicate panics, the current and unvisited
    # elements still belong to v and must be dropped by the caller.
    write = read = 0
    try:
        while read < len(v):
            keep = predicate(_RpMapRef(v, read) if boxed else v[read])
            value = v[read]
            read += 1
            if keep:
                v[write] = value
                write += 1
            elif drop:
                drop(value)
    finally:
        del v[write:read]


def _rp_vec_dedup(v, drop=None):
    if len(v) < 2:
        return
    write = 1
    for read in range(1, len(v)):
        if v[read] != v[write - 1]:
            v[write] = v[read]
            write += 1
        elif drop:
            drop(v[read])
    del v[write:]


def _rp_vec_drain(v, start=None, end=None, loc=None):
    n = len(v)
    s = 0 if start is None else start
    e = n if end is None else end
    if s < 0 or s > n:
        _rp_panic("range start index " + str(s) + " out of range for slice of length " + str(n), loc)
    if e < 0 or e > n:
        _rp_panic("range end index " + str(e) + " out of range for slice of length " + str(n), loc)
    if s > e:
        _rp_panic("slice index starts at " + str(s) + " but ends at " + str(e), loc)
    out = list(v[s:e])
    del v[s:e]
    return out


def _rp_vec_extend(v, it, copied=False):
    source = _rp_into_iter(it)
    v.extend(map(_rp_cp, source) if copied else source)


class _RpTupleRef:
    """Project a field of a tuple while keeping the owning place addressable."""
    __slots__ = ("parent", "field")

    def __init__(self, parent, field):
        self.parent, self.field = parent, field

    def __getitem__(self, index):
        if index != 0:
            raise IndexError(index)
        return self.parent[0][self.field]

    def __setitem__(self, index, value):
        if index != 0:
            raise IndexError(index)
        old = self.parent[0]
        i = self.field
        self.parent[0] = old[:i] + (value,) + old[i + 1:]


def _rp_iter_mut(seq):
    """Yield a stable reference to each slot, even through lazy adapters."""
    return (_RpMapRef(seq, i) for i in range(len(seq)))


def _rp_assign_referent(dest, value):
    """Aggregate references use the mutable Python object as their storage."""
    if isinstance(dest, list):
        dest[:] = value
    elif isinstance(dest, (dict, set)):
        dest.clear()
        dest.update(value)
    else:
        for field in type(dest).__slots__:
            setattr(dest, field, getattr(value, field))


class _RpAggregateRef:
    """Give an existing aggregate reference a replaceable slot for std::mem."""
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def __getitem__(self, index):
        # Shallow transfer, preserving ownership of individual fields.
        return _rp_copy.copy(self.value)

    def __setitem__(self, index, value):
        _rp_assign_referent(self.value, value)


class _RpAttrRef:
    """The same one-element reference interface as an address-taken local."""
    __slots__ = ("owner", "field")

    def __init__(self, owner, field):
        self.owner, self.field = owner, field

    def __getitem__(self, index):
        if index != 0:
            raise IndexError(index)
        return getattr(self.owner, self.field)

    def __setitem__(self, index, value):
        if index != 0:
            raise IndexError(index)
        setattr(self.owner, self.field, value)


def _rp_index_ref(seq, index, loc):
    _rp_index(seq, index, loc)  # check bounds even when the reference is unused
    return _RpMapRef(seq, index)


class _RpMapRef:
    """One-element mutable ref box (`box[0]`) backed directly by `m[key]`."""
    __slots__ = ("_map", "_key")

    def __init__(self, m, key):
        self._map = m
        self._key = key

    def __getitem__(self, idx):
        if idx != 0:
            raise IndexError(idx)
        return self._map[self._key]

    def __setitem__(self, idx, val):
        if idx != 0:
            raise IndexError(idx)
        self._map[self._key] = val

    def __len__(self):
        return 1

    def __iter__(self):
        yield self._map[self._key]

    def __repr__(self):
        return "[" + _rp_debug(self._map[self._key]) + "]"


class _RpBTreeMap(dict):
    def items(self):
        return ((k, self[k]) for k in sorted(self, key=_rp_order_key))


def _rp_take_contents(collection):
    """Leave the old binding empty before running any user destructors."""
    values = type(collection)(collection)
    collection.clear()
    return values


class _RpEntry:
    """Rust `Entry<'a, K, V>` view over a Python dict."""
    __slots__ = ("_map", "_key")

    def __init__(self, m, key):
        self._map = m
        self._key = key

    def or_insert(self, default, drop=None):
        if self._key not in self._map:
            self._map[self._key] = default
        elif drop is not None:
            drop(default)
        return _RpMapRef(self._map, self._key)

    def or_insert_with(self, f):
        if self._key not in self._map:
            self._map[self._key] = f()
        return _RpMapRef(self._map, self._key)

    def and_modify(self, f, boxed=True):
        if self._key in self._map:
            f(_RpMapRef(self._map, self._key) if boxed else self._map[self._key])
        return self


def _rp_entry(m, key):
    return _RpEntry(m, _rp_key(key))


def _rp_map_iter(m, sorted_keys=False, boxed=False):
    keys = sorted(m, key=_rp_order_key) if sorted_keys else m
    return _RpListIter([(k, _RpMapRef(m, k) if boxed else m[k]) for k in keys])


def _rp_map_insert(m, key, value):
    key = _rp_key(key)
    previous = _rp_map_get(m, key)
    m[key] = value
    return previous


def _rp_map_remove(m, key):
    key = _rp_key(key)
    return _RpSome(m.pop(key)) if key in m else None


def _rp_set_remove(s, value):
    value = _rp_key(value)
    if value not in s:
        return False
    s.remove(value)
    return True


def _rp_map_view(m, op, sorted_keys, boxed=True):
    keys = sorted(m, key=_rp_order_key) if sorted_keys else list(m)
    if op == "keys":
        return _RpListIter(keys)
    if op == "values_mut" and boxed:
        return _RpListIter([_RpMapRef(m, k) for k in keys])
    return _RpListIter([m[k] for k in keys])


def _rp_map_get_mut(m, key, boxed=True):
    key = _rp_key(key)
    if key not in m:
        return None
    return _RpSome(_RpMapRef(m, key) if boxed else m[key])


def _rp_map_index(mapping, key, loc):
    try:
        return mapping[_rp_key(key)]
    except KeyError:
        _rp_panic("no entry found for key", loc)


def _rp_map_get(m, key):
    key = _rp_key(key)
    if key in m:
        return _RpSome(m[key])
    return None


def _rp_iabs(x, loc=None):
    if _RP_OVERFLOW and x == -(1 << 63):
        _rp_panic("attempt to negate with overflow", loc)
    return _rp_wrap_i64(abs(x))


def _rp_ipow(x, exp, loc=None):
    if exp < 0:
        _rp_panic("negative exponent in integer pow", loc)
    res = x ** exp
    if _RP_OVERFLOW and (res < -(1 << 63) or res > (1 << 63) - 1):
        _rp_panic("attempt to multiply with overflow", loc)
    return _rp_wrap_i64(res)


def _rp_join(seq, sep):
    return sep.join(_rp_to_string(x) for x in seq)


class _RpFile:
    __slots__ = ("f",)

    def __init__(self, f):
        self.f = f

    def close(self):
        # File::drop ignores close errors. Explicit scope cleanup handles
        # named owners, while temporaries and consuming iterators may hold
        # the last Python reference to the same file.
        if not self.f.closed:
            try:
                self.f.close()
            except OSError:
                pass

    def __del__(self):
        self.close()


class _RpIoError:
    """Minimal Rust `std::io::Error` representation."""
    __slots__ = ("message", "errno")

    def __init__(self, message, errno=None):
        self.message = str(message)
        self.errno = errno

    def raw_os_error(self):
        return self.errno

    def to_string(self):
        return str(self)

    def __str__(self):
        if self.errno is not None:
            return f"{self.message} (os error {self.errno})"
        return self.message

    def __repr__(self):
        return f"IoError({self.message!r}, errno={self.errno!r})"


def _rp_io_error(exc_or_msg):
    if isinstance(exc_or_msg, _RpIoError):
        return exc_or_msg
    if isinstance(exc_or_msg, OSError):
        msg = exc_or_msg.strerror or str(exc_or_msg)
        return _RpIoError(msg, exc_or_msg.errno)
    return _RpIoError(str(exc_or_msg), None)


def _rp_file_open(path, loc=None):
    try:
        return _RpOk(_RpFile(open(str(path), "rb")))
    except (OSError, ValueError) as exc:
        return _RpErr(_rp_io_error(exc))


def _rp_file_create(path):
    try:
        return _RpOk(_RpFile(open(str(path), "wb", buffering=0)))
    except (OSError, ValueError) as exc:
        return _RpErr(_rp_io_error(exc))


def _rp_io_raw_bytes(value):
    return value.encode("utf-8") if isinstance(value, str) else bytes(value)


def _rp_io_cursor(value):
    return _RpFile(_rp_io.BytesIO(_rp_io_raw_bytes(value)))


def _rp_stream(handle):
    if isinstance(handle, _RpFile):
        return handle.f
    if isinstance(handle, (list, bytes)):
        return _rp_io.BytesIO(bytes(handle))
    # Using one byte stream for line and bulk reads preserves CRLF, byte
    # counts and the position after a UTF-8 decoding error.
    return getattr(handle, "buffer", handle)


def _rp_read_text(stream, line=False):
    raw = stream.readline() if line else stream.read()
    return raw if isinstance(raw, str) else raw.decode("utf-8")


def _rp_read_error(exc):
    if isinstance(exc, UnicodeDecodeError):
        return _RpErr(_rp_io_error("stream did not contain valid UTF-8"))
    return _RpErr(_rp_io_error(exc))


def _rp_io_read_to_string(handle):
    try:
        return _RpOk(_rp_read_text(_rp_stream(handle)))
    except (OSError, UnicodeDecodeError) as exc:
        return _rp_read_error(exc)


def _rp_fs_read_to_string(path):
    try:
        with open(str(path), "rb") as stream:
            return _RpOk(_rp_read_text(stream))
    except (OSError, ValueError) as exc:
        return _rp_read_error(exc)


def _rp_fs_read(path):
    try:
        with open(str(path), "rb") as stream:
            return _RpOk(list(stream.read()))
    except (OSError, ValueError) as exc:
        return _RpErr(_rp_io_error(exc))


def _rp_fs_write(path, contents):
    try:
        with open(str(path), "wb") as stream:
            stream.write(_rp_io_raw_bytes(contents))
        return _RpOk(None)
    except (OSError, ValueError) as exc:
        return _RpErr(_rp_io_error(exc))


def _rp_write_all(handle, contents):
    try:
        raw = _rp_io_raw_bytes(contents)
        if isinstance(handle, list):
            handle.extend(raw)
        else:
            stream = _rp_stream(handle)
            if handle is not stream and hasattr(handle, "flush"):
                handle.flush()
            if isinstance(stream, _rp_io.TextIOBase):
                stream.write(raw.decode("utf-8"))
            else:
                written = 0
                while written < len(raw):
                    n = stream.write(raw[written:])
                    if not n:
                        return _RpErr(_rp_io_error("failed to write whole buffer"))
                    written += n
        return _RpOk(None)
    except (OSError, UnicodeDecodeError) as exc:
        return _rp_read_error(exc)


def _rp_file_read_to_end(f, buf, loc=None):
    try:
        data = _rp_io_raw_bytes(_rp_stream(f).read())
    except OSError as exc:
        return _RpErr(_rp_io_error(exc))
    buf.extend(data)
    return _RpOk(len(data))


def _rp_slice_read(slot, buf, method):
    view = slot[0]
    source = _rp_io.BytesIO(bytes(view))
    if method == "read_to_end":
        result = _rp_file_read_to_end(source, buf)
    else:
        result = _rp_read_into(source, buf, line=method == "read_line")
    slot[0] = view[source.tell():]
    return result


def _rp_io_lines(handle):
    stream = _rp_stream(handle)
    while True:
        try:
            line = _rp_read_text(stream, line=True)
        except UnicodeDecodeError as exc:
            yield _rp_read_error(exc)
            continue
        except OSError as exc:
            yield _rp_read_error(exc)
            return
        if not line:
            break
        if line.endswith("\n"):
            line = line[:-1]
            if line.endswith("\r"):
                line = line[:-1]
        yield _RpOk(line)


def _rp_io_bytes(handle):
    stream = _rp_stream(handle)
    while True:
        try:
            data = stream.read(1)
        except OSError as exc:
            yield _rp_read_error(exc)
            return
        if not data:
            break
        for value in _rp_io_raw_bytes(data):
            yield _RpOk(value)


def _rp_from_utf8(data, loc=None):
    try:
        return _RpOk(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _RpErr("invalid utf-8 sequence")


def _rp_io_flush():
    return _RpOk(None)


def _rp_flush(stream):
    if isinstance(stream, _RpFile):
        stream = stream.f
    if hasattr(stream, "flush"):
        try:
            stream.flush()
            return _RpOk(None)
        except OSError as exc:
            return _RpErr(_rp_io_error(exc))
    return _RpOk(None)


def _rp_stderr():
    return _rp_sys.stderr


def _rp_stdout():
    return _rp_sys.stdout


def _rp_stdin():
    return _rp_sys.stdin


def _rp_read_line(stream, buf):
    return _rp_read_into(stream, buf, line=True)


def _rp_read_into(handle, buf, line=False):
    if not (isinstance(buf, (_RpMapRef, _RpAttrRef, _RpTupleRef)) or
            isinstance(buf, list) and len(buf) == 1) or not isinstance(buf[0], str):
        return _RpErr(_rp_io_error("read buffer must be a mutable String box"))
    try:
        data = _rp_read_text(_rp_stream(handle), line)
    except (OSError, UnicodeDecodeError) as exc:
        return _rp_read_error(exc)
    buf[0] += data
    return _RpOk(len(data.encode("utf-8")))


def _rp_vec_from(x):
    if isinstance(x, str):
        return list(x.encode("utf-8"))
    if isinstance(x, (list, tuple)):
        return [_rp_clone(e) for e in x]
    return list(x)


def _rp_write(target, text):
    s = _rp_to_string(text)
    if isinstance(target, (_RpMapRef, _RpAttrRef, _RpTupleRef)):
        target[0] = target[0] + s
        return _RpOk(None)
    if isinstance(target, list):
        if len(target) == 1 and isinstance(target[0], str):
            target[0] = target[0] + s
            return _RpOk(None)
        return _RpErr("write target list is not a String box")
    if isinstance(target, _RpFile):
        try:
            mode = getattr(target.f, "mode", "")
            if "b" in mode:
                target.f.write(s.encode("utf-8"))
            else:
                target.f.write(s)
            return _RpOk(None)
        except OSError as exc:
            return _RpErr(_rp_io_error(exc))
    if hasattr(target, "write"):
        try:
            target.write(s)
            return _RpOk(None)
        except OSError as exc:
            return _RpErr(_rp_io_error(exc))
    return _RpErr(_rp_io_error("unsupported write target"))


def _rp_writeln(target, text):
    return _rp_write(target, _rp_to_string(text) + "\n")


def _rp_process_exit(code):
    _rp_sys.exit(int(code))


def _rp_env_args():
    return list(_rp_sys.argv)


def _rp_file_read_to_string(handle, buf):
    if isinstance(handle, (str, _rp_os.PathLike)):
        try:
            with open(handle, "rb") as source:
                return _rp_read_into(source, buf)
        except OSError as exc:
            return _RpErr(_rp_io_error(exc))
    return _rp_read_into(handle, buf)


def _rp_count(it):
    n = 0
    for _ in it:
        n += 1
    return n


def _rp_take(it, n):
    return _RpTake(it, n)


def _rp_skip(it, n):
    return _RpSkip(it, n)


def _rp_rev(it):
    return _RpRev(it)


def _rp_next(it, loc=None):
    try:
        return _RpSome(next(it))
    except StopIteration:
        return None


# indexing + slicing. slices are copies (a new list / str): this compiler has no
# unsized types and no views.
def _rp_index(v, i, loc=None):
    n = len(v)
    if i < 0 or i >= n:
        _rp_panic("index out of bounds: the len is " + str(n) + " but the index is " + str(i), loc)
    return v[i]


def _rp_set_index(v, i, val, loc=None):
    n = len(v)
    if i < 0 or i >= n:
        _rp_panic("index out of bounds: the len is " + str(n) + " but the index is " + str(i), loc)
    v[i] = val


class _RpSlice(list):
    """Borrowed view into a list/Vec (`&[T]` / `&mut [T]`), Rust-like aliasing."""

    def __init__(self, src, start, end):
        super().__init__()
        self._src = src
        self._start = start
        self._end = end

    def __len__(self):
        return self._end - self._start

    def __getitem__(self, idx):
        n = self._end - self._start
        if isinstance(idx, slice):
            st, sp, step = idx.indices(n)
            if step != 1:
                return [self._src[self._start + i] for i in range(st, sp, step)]
            return _RpSlice(self._src, self._start + st, self._start + sp)
        if idx < 0:
            idx += n
        if idx < 0 or idx >= n:
            raise IndexError("index out of bounds")
        return self._src[self._start + idx]

    def __setitem__(self, idx, val):
        n = self._end - self._start
        if idx < 0:
            idx += n
        if idx < 0 or idx >= n:
            raise IndexError("index out of bounds")
        self._src[self._start + idx] = val

    def __iter__(self):
        for i in range(self._start, self._end):
            yield self._src[i]

    def sort(self, *, key=None):
        for i, value in enumerate(sorted(self, key=key)):
            self[i] = value

    def reverse(self):
        for i in range(len(self) // 2):
            j = len(self) - 1 - i
            self[i], self[j] = self[j], self[i]

    def __contains__(self, value):
        return any(item == value for item in self)

    def __reversed__(self):
        return (self[i] for i in range(len(self) - 1, -1, -1))

    def __repr__(self):
        return _rp_debug(self)

    def __eq__(self, other):
        if isinstance(other, (list, tuple, _RpSlice)):
            return list(self) == list(other)
        return NotImplemented

    def __ne__(self, other):
        r = self.__eq__(other)
        return NotImplemented if r is NotImplemented else not r


def _rp_slice_swap(v, i, j, loc=None):
    a, b = _rp_index(v, i, loc), _rp_index(v, j, loc)
    v[i], v[j] = b, a


def _rp_rotate(v, n, right, loc=None):
    if n < 0 or n > len(v):
        _rp_panic("assertion failed: " + ("k" if right else "mid") + " <= self.len()", loc)
    split = len(v) - n if right else n
    items = list(v)
    for i, value in enumerate(items[split:] + items[:split]):
        v[i] = value


def _rp_get_item(seq, index, boxed):
    if index < 0 or index >= len(seq):
        return None
    return _RpSome(_RpMapRef(seq, index) if boxed else seq[index])


def _rp_get_last(seq, boxed):
    return _rp_get_item(seq, len(seq) - 1, boxed)


def _rp_get_range(seq, start, end, incl):
    start = start if start is not None else 0
    end = end + int(incl) if end is not None else len(seq)
    if not 0 <= start <= end <= len(seq):
        return None
    return _RpSome(_RpSlice(seq, start, end))


def _rp_split_end(seq, last, boxed):
    if not seq:
        return None
    n = len(seq)
    index = n - 1 if last else 0
    item = _RpMapRef(seq, index) if boxed else seq[index]
    rest = _RpSlice(seq, 0, n - 1) if last else _RpSlice(seq, 1, n)
    return _RpSome((item, rest))


def _rp_chunks(seq, size, op, loc):
    if size <= 0:
        msg = "window size must be non-zero" if op == "windows" else "chunk size must be non-zero"
        _rp_panic(msg, loc)
    n = len(seq)
    step = 1 if op == "windows" else size
    stop = n - size + 1 if op == "windows" or "exact" in op else n
    return (_RpSlice(seq, i, min(i + size, n)) for i in range(0, stop, step))


def _rp_slice(v, start, end, incl, loc=None):
    n = len(v)
    if start is None:
        start = 0
    if start > n:
        _rp_panic("range start index " + str(start) + " out of range for slice of length " + str(n), loc)
    if end is None:
        end = n
    elif incl:
        if end >= n:
            _rp_panic("range end index " + str(end) + " out of range for slice of length " + str(n), loc)
        end = end + 1
    if start > end:
        _rp_panic("slice index starts at " + str(start) + " but ends at " + str(end), loc)
    if end > n:
        _rp_panic("range end index " + str(end) + " out of range for slice of length " + str(n), loc)
    return _RpSlice(v, start, end)


def _rp_to_vec(x):
    """`to_vec()` — a fresh owned Vec cloned out of a slice/Vec/array view."""
    if isinstance(x, _RpSlice):
        return [_rp_clone(x._src[i]) for i in range(x._start, x._end)]
    return [_rp_clone(e) for e in x]


def _rp_str_boundary(s, idx, loc=None, *, side="start", data=None):
    """Check the byte index without re-encoding the entire string per endpoint."""
    if data is None:
        data = s.encode("utf-8")
    n = len(data)
    if idx < 0 or idx > n:
        _rp_panic(f"{side} byte index {idx} is out of bounds for string of length {n}", loc)
    if idx == n or (data[idx] & 0xC0) != 0x80:
        return
    start = idx
    while (data[start] & 0xC0) == 0x80:
        start -= 1
    lead = data[start]
    end = start + (2 if lead < 0xE0 else 3 if lead < 0xF0 else 4)
    ch = _RpChar(data[start:end].decode("utf-8"))
    _rp_panic(f"{side} byte index {idx} is not a char boundary; it is inside "
              f"{ch!r} (bytes {start}..{end} of string)", loc)


def _rp_slice_str(s, start, end, incl, loc=None):
    data = s.encode("utf-8")
    start = 0 if start is None else start
    end = len(data) if end is None else end + int(incl)
    _rp_str_boundary(s, start, loc, data=data)
    _rp_str_boundary(s, end, loc, side="end", data=data)
    if start > end:
        _rp_panic("slice index starts at " + str(start) + " but ends at " + str(end), loc)
    return data[start:end].decode("utf-8")


def _rp_as_bytes(s):
    return list(_rp_to_string(s).encode("utf-8"))


def _rp_bytes_iter(s):
    return _RpListIter(_rp_as_bytes(s))


def _rp_char_indices(s):
    t = _rp_to_string(s)
    out = []
    off = 0
    for ch in t:
        out.append((off, _RpChar(ch)))
        off += len(ch.encode("utf-8"))
    return _RpListIter(out)


def _rp_find(s, pat):
    t = _rp_to_string(s)
    p = _rp_to_string(pat)
    i = t.find(p)
    if i < 0:
        return None
    return _RpSome(len(t[:i].encode("utf-8")))


def _rp_rfind(s, pat):
    t = _rp_to_string(s)
    p = _rp_to_string(pat)
    i = t.rfind(p)
    if i < 0:
        return None
    return _RpSome(len(t[:i].encode("utf-8")))


def _rp_char_len_utf8(c):
    return len(str(c).encode("utf-8"))


def _rp_char_len_utf16(c):
    return len(str(c).encode("utf-16-le")) // 2


def _rp_char_from_u32(v):
    v = int(v)
    if v < 0 or v > 0x10FFFF or (0xD800 <= v <= 0xDFFF):
        return None
    return _RpSome(_RpChar(chr(v)))


def _rp_char_from_digit(v, radix):
    v = int(v)
    radix = int(radix)
    if radix < 2 or radix > 36 or v >= radix:
        return None
    if v < 10:
        return _RpSome(_RpChar(chr(48 + v)))
    return _RpSome(_RpChar(chr(87 + v)))


def _rp_char_is_ascii(c):
    return ord(str(c)[0]) < 128 if str(c) else False


def _rp_char_is_ascii_alpha(c):
    s = str(c)
    return len(s) == 1 and s.isascii() and s.isalpha()


def _rp_char_is_ascii_alnum(c):
    s = str(c)
    return len(s) == 1 and s.isascii() and s.isalnum()


def _rp_char_is_ascii_digit(c):
    s = str(c)
    return len(s) == 1 and s.isascii() and s.isdigit()


def _rp_char_is_ascii_upper(c):
    s = str(c)
    return len(s) == 1 and s.isascii() and s.isupper()


def _rp_char_is_ascii_lower(c):
    s = str(c)
    return len(s) == 1 and s.isascii() and s.islower()


def _rp_char_is_ascii_hex(c):
    return str(c) in "0123456789abcdefABCDEF"


def _rp_char_is_ascii_ws(c):
    return str(c) in " \t\n\r\x0b\x0c"


def _rp_char_is_ascii_punct(c):
    s = str(c)
    return len(s) == 1 and s.isascii() and not (s.isalnum() or s.isspace() or s == "")
