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


def _rp_debug(val):
    if val is True:
        return "true"
    if val is False:
        return "false"
    if isinstance(val, str):
        return '"' + val.replace("\\", "\\\\").replace('"', '\\"') \
            .replace("\n", "\\n").replace("\t", "\\t") + '"'
    if isinstance(val, list):
        return "[" + ", ".join(_rp_debug(x) for x in val) + "]"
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


def _rp_fmt_one(val, spec):
    if spec.startswith(":"):
        spec = spec[1:]
    if spec == "":
        if val is True:
            return "true"
        if val is False:
            return "false"
        return str(val)
    if spec == "?":
        return _rp_debug(val)
    if spec.startswith("."):
        return format(val, spec + ("" if spec[-1] in "feg" else "f"))
    return str(val)


def _rp_print(fmt, *args):
    _rp_sys.stdout.write(_rp_fmt(fmt, args))


def _rp_println(fmt, *args):
    _rp_sys.stdout.write(_rp_fmt(fmt, args) + "\n")


def _rp_println_raw():
    _rp_sys.stdout.write("\n")


def _rp_format(fmt, *args):
    return _rp_fmt(fmt, args)


def _rp_to_string(x):
    return _rp_fmt_one(x, "")


def _rp_clone(x):
    return _rp_copy.deepcopy(x)


def _rp_vec_pop(v):
    if v:
        return _RpSome(v.pop())
    return None


def _rp_unwrap(x):
    if isinstance(x, (_RpSome, _RpOk)):
        return x.value
    if x is None:
        _rp_sys.stderr.write("thread 'main' panicked at 'called `Option::unwrap()` on a `None` value'\n")
        _rp_sys.exit(101)
    if isinstance(x, _RpErr):
        _rp_sys.stderr.write("thread 'main' panicked at 'called `Result::unwrap()` on an `Err` value: " + _rp_debug(x.value) + "'\n")
        _rp_sys.exit(101)
    return x


def _rp_unwrap_or(x, default):
    if isinstance(x, (_RpSome, _RpOk)):
        return x.value
    return default


def _rp_panic(msg):
    _rp_sys.stderr.write("thread 'main' panicked at '" + str(msg) + "'\n")
    _rp_sys.exit(101)


def _rp_assert(cond, msg):
    if not cond:
        _rp_panic("assertion failed" + (": " + str(msg) if msg is not None else ""))


def _rp_assert_eq(left, right, msg):
    if left == right:
        return
    detail = ("assertion `left == right` failed\n  left: " + _rp_debug(left)
              + "\n right: " + _rp_debug(right))
    if msg is not None:
        detail = str(msg) + "\n" + detail
    _rp_panic(detail)


def _rp_idiv(a, b):
    if b == 0:
        _rp_panic("attempt to divide by zero")
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


def _rp_imod(a, b):
    if b == 0:
        _rp_panic("attempt to calculate the remainder with a divisor of zero")
    return a - _rp_idiv(a, b) * b


def _rp_contains(haystack, needle):
    return _rp_to_string(needle) in haystack


def _rp_split(s, sep):
    sep = _rp_to_string(sep)
    if sep == "":
        _rp_panic("cannot split by an empty separator in this toy")
    return s.split(sep)


def _rp_parse_i64(s):
    t = _rp_to_string(s)
    body = t[1:] if t[:1] in "+-" else t
    if body == "" or not body.isdigit():
        return _RpErr("invalid digit found in string")
    try:
        return _RpOk(int(t))
    except ValueError:
        return _RpErr("number too large to fit in target type")


# iterator adapters: eager lists, because laziness is an optimization
def _rp_map(it, f):
    return [f(x) for x in it]


def _rp_filter(it, f):
    return [x for x in it if f(x)]


def _rp_enumerate(it):
    return list(enumerate(it))


def _rp_sum(it):
    return sum(it)


def _rp_collect(it):
    return list(it)


def _rp_count(it):
    return len(it)


def _rp_take(it, n):
    return list(it)[:n]


def _rp_skip(it, n):
    return list(it)[n:]


def _rp_rev(it):
    return list(reversed(list(it)))


# indexing + slicing. slices are copies (a new list / str): this toy has no
# unsized types and no views.
def _rp_index(v, i):
    n = len(v)
    if i < 0 or i >= n:
        _rp_panic("index out of bounds: the len is " + str(n) + " but the index is " + str(i))
    return v[i]


def _rp_set_index(v, i, val):
    n = len(v)
    if i < 0 or i >= n:
        _rp_panic("index out of bounds: the len is " + str(n) + " but the index is " + str(i))
    v[i] = val


def _rp_slice(v, start, end, incl):
    n = len(v)
    if start is None:
        start = 0
    if start > n:
        _rp_panic("range start index " + str(start) + " out of range for slice of length " + str(n))
    if end is None:
        end = n
    elif incl:
        if end >= n:
            _rp_panic("range end index " + str(end) + " out of range for slice of length " + str(n))
        end = end + 1
    if start > end:
        _rp_panic("slice index starts at " + str(start) + " but ends at " + str(end))
    if end > n:
        _rp_panic("range end index " + str(end) + " out of range for slice of length " + str(n))
    return list(v[start:end])


def _rp_slice_str(s, start, end, incl):
    n = len(s)
    if start is None:
        start = 0
    if start > n:
        _rp_panic("char index " + str(start) + " is out of bounds of `" + s + "`")
    if end is None:
        end = n
    elif incl:
        if end >= n:
            _rp_panic("char index " + str(end) + " is out of bounds of `" + s + "`")
        end = end + 1
    if start > end:
        _rp_panic("slice index starts at " + str(start) + " but ends at " + str(end))
    if end > n:
        _rp_panic("char index " + str(end) + " is out of bounds of `" + s + "`")
    return s[start:end]
'''
