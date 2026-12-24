"""Runtime shim embedded into every compiled .py file.

The generated file is self-contained: you can run it with plain CPython
without installing anything. That is the "zero dependencies except Python" part.
"""

RUNTIME = r'''
# ═══════════════════════════════════════════════════════════════════════
# rustinpeace runtime (embedded; this is what "blazingly slow" looks like)
# ═══════════════════════════════════════════════════════════════════════
import sys as _rp_sys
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


class _RpChar(str):
    """A single Rust char: behaves like a Python str everywhere except Debug."""

    def __repr__(self):
        s = str(self)
        if s == "\\":
            return "'\\\\'"
        if s == "'":
            return "'\\''"
        if s == "\n":
            return "'\\n'"
        if s == "\r":
            return "'\\r'"
        if s == "\t":
            return "'\\t'"
        if s == "\0":
            return "'\\0'"
        return "'" + s + "'"


def _rp_debug(val):
    if val is True:
        return "true"
    if val is False:
        return "false"
    if isinstance(val, _RpChar):
        return repr(val)
    if isinstance(val, str):
        return '"' + val.replace("\\", "\\\\").replace('"', '\\"') \
            .replace("\n", "\\n").replace("\t", "\\t") + '"'
    if isinstance(val, list):
        return "[" + ", ".join(_rp_debug(x) for x in val) + "]"
    if isinstance(val, tuple):
        inner = ", ".join(_rp_debug(x) for x in val)
        return "(" + inner + ("," if len(val) == 1 else "") + ")"
    if isinstance(val, dict):
        return "{" + ", ".join(f"{_rp_debug(k)}: {_rp_debug(v)}" for k, v in val.items()) + "}"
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


def _rp_f2i(x):
    # Rust's float-to-int `as` cast: truncate toward zero, saturating, NaN -> 0.
    if x != x:
        return 0
    if x >= float(1 << 63):
        return (1 << 63) - 1
    if x <= -float(1 << 63):
        return -(1 << 63)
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


def _rp_contains(haystack, needle):
    return _rp_to_string(needle) in haystack


def _rp_split(s, sep, loc=None):
    sep = _rp_to_string(sep)
    if sep == "":
        _rp_panic("cannot split by an empty separator in this compiler", loc)
    return _RpListIter(s.split(sep))


def _rp_parse_i64(s):
    t = _rp_to_string(s)
    body = t[1:] if t[:1] in "+-" else t
    if body == "" or not body.isdigit():
        return _RpErr("invalid digit found in string")
    try:
        return _RpOk(int(t))
    except ValueError:
        return _RpErr("number too large to fit in target type")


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
    raise TypeError("nth is only implemented for std::env::args_os() in this compiler")


def _rp_into_string(x):
    return _RpOk(x)


def _rp_result_ok(r):
    if isinstance(r, _RpOk):
        return _RpSome(r.value)
    return None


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
    return (list(v[:i]), list(v[i:]))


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


def _rp_once(x):
    return _RpListIter([x])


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


def _rp_file_open(path, loc=None):
    try:
        return _RpOk(_RpFile(open(str(path), "rb")))
    except OSError as exc:
        return _RpErr("No such file or directory (os error %s)" % (exc.errno,))


def _rp_file_read_to_end(f, buf, loc=None):
    try:
        data = f.f.read()
    except OSError as exc:
        return _RpErr(str(exc))
    buf.extend(data)
    return _RpOk(len(data))


def _rp_from_utf8(data, loc=None):
    try:
        return _RpOk(bytes(data).decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return _RpErr("invalid utf-8 sequence")


def _rp_io_flush():
    return _RpOk(None)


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
    return list(v[start:end])


def _rp_slice_str(s, start, end, incl, loc=None):
    n = len(s)
    if start is None:
        start = 0
    if start > n:
        _rp_panic("char index " + str(start) + " is out of bounds of `" + s + "`", loc)
    if end is None:
        end = n
    elif incl:
        if end >= n:
            _rp_panic("char index " + str(end) + " is out of bounds of `" + s + "`", loc)
        end = end + 1
    if start > end:
        _rp_panic("slice index starts at " + str(start) + " but ends at " + str(end), loc)
    if end > n:
        _rp_panic("char index " + str(end) + " is out of bounds of `" + s + "`", loc)
    return s[start:end]
'''
