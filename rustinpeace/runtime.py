# ═══════════════════════════════════════════════════════════════════════
# rustinpeace runtime (embedded; this is what "blazingly slow" looks like)
# ═══════════════════════════════════════════════════════════════════════
import sys as _rp_sys
import struct as _rp_struct
import copy as _rp_copy
import os as _rp_os
import math as _rp_math


class _RpSome:
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def __repr__(self):
        return "Some(" + _rp_debug(self.value) + ")"


class _RpOk:
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

    def __repr__(self):
        return "Ok(" + _rp_debug(self.value) + ")"


class _RpErr:
    __slots__ = ("value",)

    def __init__(self, value):
        self.value = value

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
    if o < 0x20 or o == 0x7F:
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
    if val is True:
        return "true"
    if val is False:
        return "false"
    if isinstance(val, _RpChar):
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
    if isinstance(val, (_RpSome, _RpOk, _RpErr)):
        return repr(val)
    return repr(val)


def _rp_fmt(fmt, args):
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


def _rp_drop(x):
    """Run destructors for a value (Drop::drop then fields, recursively)."""
    if x is None:
        return
    if isinstance(x, (list, tuple)):
        for item in reversed(x):
            _rp_drop(item)
        return
    if isinstance(x, (_RpSome, _RpOk, _RpErr)):
        _rp_drop(x.value)
        return
    cls = type(x)
    fn = getattr(cls, "_rp_drop_impl", None)
    if fn is not None:
        fn(x)
    for slot in getattr(cls, "__slots__", ()):
        try:
            v = getattr(x, slot)
        except AttributeError:
            continue
        if v is not None and (getattr(type(v), "_rp_drop_impl", None) is not None
                              or isinstance(v, (list, tuple, _RpSome, _RpOk, _RpErr))
                              or getattr(type(v), "__slots__", ())):
            _rp_drop(v)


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
    _rp_sys.exit(101)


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
    if b == 0.0:
        return float("nan")
    return _rp_math.fmod(a, b)


def _rp_contains(haystack, needle):
    return _rp_to_string(needle) in haystack


def _rp_split(s, sep, loc=None):
    sep = _rp_to_string(sep)
    if sep == "":
        _rp_panic("cannot split by an empty separator in this compiler", loc)
    return _RpListIter(s.split(sep))


def _rp_parse_int(s, bits=64, signed=True):
    t = _rp_to_string(s)
    neg = False
    if t.startswith("-"):
        if not signed:
            return _RpErr("invalid digit found in string")
        neg = True
        body = t[1:]
    elif t.startswith("+"):
        body = t[1:]
    else:
        body = t
    if body == "" or not (body.isascii() and body.isdigit()):
        return _RpErr("invalid digit found in string")
    try:
        val = -int(body) if neg else int(body)
    except ValueError:
        return _RpErr("number too large to fit in target type")
    if signed:
        lo = -(1 << (bits - 1))
        hi = (1 << (bits - 1)) - 1
    else:
        lo = 0
        hi = (1 << bits) - 1
    if val < lo:
        return _RpErr("number too small to fit in target type")
    if val > hi:
        return _RpErr("number too large to fit in target type")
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
    raise TypeError("this iterator cannot be cloned in this compiler")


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


def _rp_result_ok(r):
    if isinstance(r, _RpOk):
        return _RpSome(r.value)
    return None


def _rp_option_ok_or(opt, err):
    if isinstance(opt, _RpSome):
        return _RpOk(opt.value)
    return _RpErr(err)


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
        self._it = iter(list(it)[::-1])

    def __next__(self):
        return next(self._it)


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
    return _RpChain(a, b)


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


def _rp_collect(it):
    return list(it)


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
    return _RpZip(a, b)


def _rp_collect_map(it):
    return {k: v for k, v in it}


def _rp_collect_set(it):
    return set(it)


def _rp_set_insert(s, x):
    if x in s:
        return False
    s.add(x)
    return True


def _rp_set_contains(s, x):
    return x in s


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


def _rp_vec_dedup(v):
    if len(v) < 2:
        return
    write = 1
    for read in range(1, len(v)):
        if v[read] != v[write - 1]:
            v[write] = v[read]
            write += 1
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


def _rp_vec_extend(v, it):
    v.extend(it)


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


class _RpEntry:
    """Rust `Entry<'a, K, V>` view over a Python dict."""
    __slots__ = ("_map", "_key")

    def __init__(self, m, key):
        self._map = m
        self._key = key

    def or_insert(self, default):
        if self._key not in self._map:
            self._map[self._key] = default
        return _RpMapRef(self._map, self._key)

    def or_insert_with(self, f):
        if self._key not in self._map:
            self._map[self._key] = f()
        return _RpMapRef(self._map, self._key)

    def and_modify(self, f):
        if self._key in self._map:
            f(_RpMapRef(self._map, self._key))
        return self


def _rp_entry(m, key):
    return _RpEntry(m, key)


def _rp_map_iter(m, sorted_keys=False):
    if sorted_keys:
        return _RpListIter([(k, m[k]) for k in sorted(m.keys())])
    return _RpListIter(list(m.items()))


def _rp_map_get(m, key):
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
    except OSError as exc:
        return _RpErr(_rp_io_error(exc))


def _rp_file_read_to_end(f, buf, loc=None):
    try:
        data = f.f.read()
    except OSError as exc:
        return _RpErr(_rp_io_error(exc))
    buf.extend(data)
    return _RpOk(len(data))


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
    if isinstance(buf, _RpMapRef):
        if not isinstance(buf[0], str):
            return _RpErr("read_line buffer must be a mutable String box")
    elif not (isinstance(buf, list) and len(buf) == 1 and isinstance(buf[0], str)):
        return _RpErr("read_line buffer must be a mutable String box")
    try:
        line = stream.readline()
    except OSError as exc:
        return _RpErr(_rp_io_error(exc))
    buf[0] = buf[0] + line
    return _RpOk(len(line.encode("utf-8")))


def _rp_vec_from(x):
    if isinstance(x, str):
        return list(x.encode("utf-8"))
    if isinstance(x, (list, tuple)):
        return [_rp_clone(e) for e in x]
    return list(x)


def _rp_write(target, text):
    s = _rp_to_string(text)
    if isinstance(target, _RpMapRef):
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


def _rp_file_read_to_string(path, buf):
    if isinstance(buf, _RpMapRef):
        if not isinstance(buf[0], str):
            return _RpErr(_rp_io_error("read_to_string buffer must be a mutable String box"))
    elif not (isinstance(buf, list) and len(buf) == 1 and isinstance(buf[0], str)):
        return _RpErr(_rp_io_error("read_to_string buffer must be a mutable String box"))
    try:
        if isinstance(path, _RpFile):
            raw = path.f.read()
            if isinstance(raw, (bytes, bytearray)):
                data = raw.decode("utf-8")
                nbytes = len(raw)
            else:
                data = raw
                nbytes = len(data.encode("utf-8"))
        else:
            with open(str(path), "r", encoding="utf-8") as f:
                data = f.read()
            nbytes = len(data.encode("utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        return _RpErr(_rp_io_error(exc))
    buf[0] = buf[0] + data
    return _RpOk(nbytes)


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
                return [self._src[self._start + i] for i in range(st, n, step)]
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

    def __repr__(self):
        return _rp_debug(self)

    def __eq__(self, other):
        if isinstance(other, (list, tuple, _RpSlice)):
            return list(self) == list(other)
        return NotImplemented

    def __ne__(self, other):
        r = self.__eq__(other)
        return NotImplemented if r is NotImplemented else not r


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


def _rp_str_boundary(s, idx, loc=None):
    """Validate that byte offset `idx` is a UTF-8 char boundary in `s`."""
    data = s.encode("utf-8")
    n = len(data)
    if idx < 0 or idx > n:
        _rp_panic("byte index " + str(idx) + " is out of bounds of `" + s + "`", loc)
    if idx == 0 or idx == n or (data[idx] & 0xC0) != 0x80:
        return
    # idx is inside a multi-byte scalar: find its start byte and the char.
    start = idx
    while start > 0 and (data[start] & 0xC0) == 0x80:
        start -= 1
    # determine length from the leading byte
    lead = data[start]
    if lead < 0xE0:
        ln = 2
    elif lead < 0xF0:
        ln = 3
    else:
        ln = 4
    ch = data[start:start + ln].decode("utf-8")
    _rp_panic(
        "byte index " + str(idx) + " is not a char boundary; it is inside "
        + repr(ch) + " (bytes " + str(start) + ".." + str(start + ln) + ") of `" + s + "`",
        loc,
    )


def _rp_slice_str(s, start, end, incl, loc=None):
    data = s.encode("utf-8")
    n = len(data)
    if start is None:
        start = 0
    if start < 0 or start > n:
        _rp_panic("byte index " + str(start) + " is out of bounds of `" + s + "`", loc)
    _rp_str_boundary(s, start, loc)
    if end is None:
        end = n
    else:
        if incl:
            if end >= n:
                _rp_panic("byte index " + str(end) + " is out of bounds of `" + s + "`", loc)
            end = end + 1
        if end < 0 or end > n:
            _rp_panic("byte index " + str(end) + " is out of bounds of `" + s + "`", loc)
        _rp_str_boundary(s, end, loc)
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
