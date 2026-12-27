"""Unit tests for the embedded RustInPeace runtime (`runtime_source.RUNTIME`)."""

from __future__ import annotations

import io
import os
import sys
import tempfile
import unittest
from unittest import mock

from rustinpeace.runtime_source import RUNTIME


def load_runtime() -> dict:
    ns: dict = {}
    exec(compile(RUNTIME, "<runtime_source.RUNTIME>", "exec"), ns)
    return ns


class TestRuntimeEntryApi(unittest.TestCase):
    def setUp(self):
        self.rt = load_runtime()

    def test_or_insert_creates_and_mutates_map(self):
        m = {}
        ref = self.rt["_rp_entry"](m, "a").or_insert(1)
        self.assertEqual(m, {"a": 1})
        self.assertEqual(ref[0], 1)
        ref[0] += 4
        self.assertEqual(m["a"], 5)
        self.assertEqual(ref[0], 5)

    def test_or_insert_does_not_overwrite_existing(self):
        m = {"a": 10}
        ref = self.rt["_rp_entry"](m, "a").or_insert(99)
        self.assertEqual(m["a"], 10)
        ref[0] = 20
        self.assertEqual(m["a"], 20)

    def test_or_insert_with_is_lazy(self):
        m = {"k": 7}
        calls = 0

        def make_default():
            nonlocal calls
            calls += 1
            return 42

        ref_existing = self.rt["_rp_entry"](m, "k").or_insert_with(make_default)
        self.assertEqual(calls, 0)
        self.assertEqual(ref_existing[0], 7)

        ref_new = self.rt["_rp_entry"](m, "new").or_insert_with(make_default)
        self.assertEqual(calls, 1)
        self.assertEqual(ref_new[0], 42)
        self.assertEqual(m["new"], 42)

    def test_and_modify_and_chaining(self):
        m = {}
        entry = self.rt["_rp_entry"]
        for ch in "abracadabra":
            entry(m, ch).and_modify(lambda v: v.__setitem__(0, v[0] + 1)).or_insert(1)
        self.assertEqual(m, {"a": 5, "b": 2, "r": 2, "c": 1, "d": 1})

    def test_and_modify_noop_when_absent(self):
        m = {}
        called = False

        def mutate(box):
            nonlocal called
            called = True
            box[0] = 999

        ret = self.rt["_rp_entry"](m, "missing").and_modify(mutate)
        self.assertFalse(called)
        self.assertNotIn("missing", m)
        self.assertIsInstance(ret, self.rt["_RpEntry"])

    def test_map_ref_protocol_and_mem_replace(self):
        m = {"x": 10}
        ref = self.rt["_rp_entry"](m, "x").or_insert(0)
        self.assertEqual(len(ref), 1)
        self.assertEqual(list(ref), [10])
        self.assertEqual(repr(ref), "[10]")
        old = self.rt["_rp_mem_replace"](ref, 25)
        self.assertEqual(old, 10)
        self.assertEqual(m["x"], 25)
        with self.assertRaises(IndexError):
            _ = ref[1]
        with self.assertRaises(IndexError):
            ref[1] = 0

    def test_map_iter_unsorted_and_sorted(self):
        m = {"c": 3, "a": 1, "b": 2}
        it_unsorted = self.rt["_rp_map_iter"](m, sorted_keys=False)
        self.assertIsInstance(it_unsorted, self.rt["_RpIterBase"])
        self.assertEqual(list(it_unsorted), [("c", 3), ("a", 1), ("b", 2)])

        it_sorted = self.rt["_rp_map_iter"](m, sorted_keys=True)
        self.assertEqual(list(it_sorted), [("a", 1), ("b", 2), ("c", 3)])

    def test_map_iter_chained_with_adapters(self):
        m = {"z": 1, "a": 5, "m": 3}
        it = self.rt["_rp_map_iter"](m, sorted_keys=True)
        filtered = self.rt["_rp_filter"](it, lambda kv: kv[1] >= 3)
        formatted = self.rt["_rp_map"](filtered, lambda kv: f"{kv[0]}:{kv[1]}")
        self.assertEqual(self.rt["_rp_collect"](formatted), ["a:5", "m:3"])


class TestRuntimeIoEnvProcess(unittest.TestCase):
    def setUp(self):
        self.rt = load_runtime()

    def test_write_and_writeln_string_box(self):
        buf = [""]
        r1 = self.rt["_rp_write"](buf, "hello ")
        r2 = self.rt["_rp_writeln"](buf, 42)
        self.assertIsInstance(r1, self.rt["_RpOk"])
        self.assertIsInstance(r2, self.rt["_RpOk"])
        self.assertEqual(buf[0], "hello 42\n")

    def test_write_and_writeln_map_ref_string(self):
        m = {"out": ""}
        ref = self.rt["_rp_entry"](m, "out").or_insert("")
        self.assertIsInstance(self.rt["_rp_write"](ref, "foo"), self.rt["_RpOk"])
        self.assertIsInstance(self.rt["_rp_writeln"](ref, "bar"), self.rt["_RpOk"])
        self.assertEqual(m["out"], "foobar\n")

    def test_write_to_stream_and_rp_file(self):
        sio = io.StringIO()
        self.assertIsInstance(self.rt["_rp_writeln"](sio, "line"), self.rt["_RpOk"])
        self.assertEqual(sio.getvalue(), "line\n")

        with tempfile.TemporaryDirectory() as td:
            p_bin = os.path.join(td, "bin.txt")
            with open(p_bin, "wb") as raw:
                rpf = self.rt["_RpFile"](raw)
                res = self.rt["_rp_writeln"](rpf, "héllo")
                self.assertIsInstance(res, self.rt["_RpOk"])
            with open(p_bin, "rb") as raw:
                self.assertEqual(raw.read(), "héllo\n".encode("utf-8"))

            p_txt = os.path.join(td, "txt.txt")
            with open(p_txt, "w", encoding="utf-8") as raw:
                rpf = self.rt["_RpFile"](raw)
                res = self.rt["_rp_write"](rpf, "ok")
                self.assertIsInstance(res, self.rt["_RpOk"])
            with open(p_txt, "r", encoding="utf-8") as raw:
                self.assertEqual(raw.read(), "ok")

    def test_write_invalid_targets_return_err(self):
        self.assertIsInstance(self.rt["_rp_write"]([1, 2], "x"), self.rt["_RpErr"])
        self.assertIsInstance(self.rt["_rp_write"]([123], "x"), self.rt["_RpErr"])
        self.assertIsInstance(self.rt["_rp_write"](object(), "x"), self.rt["_RpErr"])

    def test_stdout_and_stderr_helpers(self):
        self.assertIs(self.rt["_rp_stderr"](), sys.stderr)
        self.assertIs(self.rt["_rp_stdout"](), sys.stdout)

    def test_process_exit(self):
        with self.assertRaises(SystemExit) as ctx:
            self.rt["_rp_process_exit"](7)
        self.assertEqual(ctx.exception.code, 7)

    def test_env_args_returns_list_copy(self):
        with mock.patch.object(sys, "argv", ["prog", "--flag", "val"]):
            args = self.rt["_rp_env_args"]()
            self.assertEqual(args, ["prog", "--flag", "val"])
            args.append("extra")
            self.assertEqual(sys.argv, ["prog", "--flag", "val"])

    def test_file_read_to_string_utf8_and_errors(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "sample.txt")
            content = "hello 🌍\n"
            with open(p, "w", encoding="utf-8", newline="") as f:
                f.write(content)

            buf = ["prefix:"]
            res = self.rt["_rp_file_read_to_string"](p, buf)
            self.assertIsInstance(res, self.rt["_RpOk"])
            self.assertEqual(res.value, len(content.encode("utf-8")))
            self.assertEqual(buf[0], "prefix:" + content)

            bad = os.path.join(td, "bad.bin")
            with open(bad, "wb") as f:
                f.write(b"\xff\xfe")
            self.assertIsInstance(self.rt["_rp_file_read_to_string"](bad, [""]), self.rt["_RpErr"])

            missing = os.path.join(td, "nope.txt")
            self.assertIsInstance(self.rt["_rp_file_read_to_string"](missing, [""]), self.rt["_RpErr"])

            self.assertIsInstance(self.rt["_rp_file_read_to_string"](p, "not-a-box"), self.rt["_RpErr"])
            self.assertIsInstance(self.rt["_rp_file_read_to_string"](p, []), self.rt["_RpErr"])
            self.assertIsInstance(self.rt["_rp_file_read_to_string"](p, ["a", "b"]), self.rt["_RpErr"])
            self.assertIsInstance(self.rt["_rp_file_read_to_string"](p, [123]), self.rt["_RpErr"])
            m = {"bad": 123}
            bad_ref = self.rt["_rp_entry"](m, "bad").or_insert(123)
            self.assertIsInstance(self.rt["_rp_file_read_to_string"](p, bad_ref), self.rt["_RpErr"])


class TestRuntimeOptionResultCombinators(unittest.TestCase):
    def setUp(self):
        self.rt = load_runtime()
        self.Some = self.rt["_RpSome"]
        self.Ok = self.rt["_RpOk"]
        self.Err = self.rt["_RpErr"]

    def test_option_ok_or(self):
        r1 = self.rt["_rp_option_ok_or"](self.Some(42), "missing")
        self.assertIsInstance(r1, self.Ok)
        self.assertEqual(r1.value, 42)

        r2 = self.rt["_rp_option_ok_or"](None, "missing")
        self.assertIsInstance(r2, self.Err)
        self.assertEqual(r2.value, "missing")

    def test_option_unwrap_or_else(self):
        called = False

        def fallback():
            nonlocal called
            called = True
            return 99

        self.assertEqual(self.rt["_rp_option_unwrap_or_else"](self.Some(5), fallback), 5)
        self.assertFalse(called)
        self.assertEqual(self.rt["_rp_option_unwrap_or_else"](None, fallback), 99)
        self.assertTrue(called)

    def test_result_unwrap_or_else(self):
        called = False

        def recover(err):
            nonlocal called
            called = True
            return f"recovered:{err}"

        self.assertEqual(self.rt["_rp_result_unwrap_or_else"](self.Ok("good"), recover), "good")
        self.assertFalse(called)
        self.assertEqual(
            self.rt["_rp_result_unwrap_or_else"](self.Err("boom"), recover),
            "recovered:boom",
        )
        self.assertTrue(called)

    def test_existing_combinators(self):
        self.assertEqual(self.rt["_rp_unwrap"](self.Some(3)), 3)
        self.assertEqual(self.rt["_rp_unwrap"](self.Ok("ok")), "ok")
        self.assertEqual(self.rt["_rp_unwrap_or"](None, 7), 7)
        self.assertEqual(self.rt["_rp_result_ok"](self.Ok(1)).value, 1)
        self.assertIsNone(self.rt["_rp_result_ok"](self.Err("x")))
        self.assertEqual(self.rt["_rp_and_then"](self.Some(2), lambda x: self.Some(x * 3)).value, 6)
        self.assertIsNone(self.rt["_rp_and_then"](None, lambda x: self.Some(x * 3)))


class TestRuntimeDebugAndExisting(unittest.TestCase):
    def setUp(self):
        self.rt = load_runtime()
        self.dbg = self.rt["_rp_debug"]
        self.Char = self.rt["_RpChar"]
        self.Some = self.rt["_RpSome"]
        self.Ok = self.rt["_RpOk"]
        self.Err = self.rt["_RpErr"]

    def test_debug_primitives_and_chars(self):
        self.assertEqual(self.dbg(True), "true")
        self.assertEqual(self.dbg(False), "false")
        self.assertEqual(self.dbg(None), "None")
        self.assertEqual(self.dbg(42), "42")
        self.assertEqual(self.dbg(1.5), "1.5")

        self.assertEqual(self.dbg(self.Char("a")), "'a'")
        self.assertEqual(self.dbg(self.Char("\\")), "'\\\\'")
        self.assertEqual(self.dbg(self.Char("'")), "'\\''")
        self.assertEqual(self.dbg(self.Char('"')), "'\"'")
        self.assertEqual(self.dbg(self.Char("\n")), "'\\n'")
        self.assertEqual(self.dbg(self.Char("\r")), "'\\r'")
        self.assertEqual(self.dbg(self.Char("\t")), "'\\t'")
        self.assertEqual(self.dbg(self.Char("\0")), "'\\0'")
        self.assertEqual(self.dbg(self.Char("\x01")), "'\\u{1}'")
        self.assertEqual(self.dbg(self.Char("\x7f")), "'\\u{7f}'")

    def test_debug_strings_escaping(self):
        self.assertEqual(self.dbg("hello"), '"hello"')
        self.assertEqual(self.dbg("a\\b\"c'd\ne\rf\tg\0h\x07"), '"a\\\\b\\"c\'d\\ne\\rf\\tg\\0h\\u{7}"')

    def test_debug_containers_and_wrappers(self):
        self.assertEqual(self.dbg(()), "()")
        self.assertEqual(self.dbg((1,)), "(1,)")
        self.assertEqual(self.dbg((1, "a", True)), '(1, "a", true)')
        self.assertEqual(self.dbg([self.Char("x"), self.Some(2)]), "['x', Some(2)]")
        self.assertEqual(
            self.dbg({"k": [self.Ok((1,)), self.Err("no")]}),
            '{"k": [Ok((1,)), Err("no")]}',
        )

    def test_fmt_with_debug_and_escaped_braces(self):
        out = self.rt["_rp_fmt"]("{{}} {} {:?}", ("hi", [self.Char("z"), False]))
        self.assertEqual(out, "{} hi ['z', false]")

    def test_existing_arithmetic_and_iterators(self):
        self.assertEqual(self.rt["_rp_iadd"](10, 5), 15)
        self.assertEqual(self.rt["_rp_wrap_i64"](1 << 63), -(1 << 63))
        self.assertEqual(self.rt["_rp_parse_i64"]("-42").value, -42)
        self.assertIsInstance(self.rt["_rp_parse_i64"]("abc"), self.Err)

        rng = self.rt["_rp_range"](1, 4, False)
        self.assertEqual(self.rt["_rp_fold"](rng, 0, lambda a, b: a + b), 6)
        self.assertEqual(self.rt["_rp_collect_map"]([(1, "a"), (2, "b")]), {1: "a", 2: "b"})
        self.assertEqual(list(self.rt["_rp_chars"]("ab")), [self.Char("a"), self.Char("b")])


class TestRuntimeWave2Primitives(unittest.TestCase):
    def setUp(self):
        self.rt = load_runtime()
        self.Some = self.rt["_RpSome"]
        self.Ok = self.rt["_RpOk"]
        self.Err = self.rt["_RpErr"]

    def test_char_classification(self):
        self.assertTrue(self.rt["_rp_char_is_alphabetic"]("A"))
        self.assertTrue(self.rt["_rp_char_is_alphabetic"]("é"))
        self.assertFalse(self.rt["_rp_char_is_alphabetic"]("5"))
        self.assertTrue(self.rt["_rp_char_is_alphanumeric"]("z"))
        self.assertTrue(self.rt["_rp_char_is_alphanumeric"]("9"))
        self.assertFalse(self.rt["_rp_char_is_alphanumeric"]("!"))
        self.assertTrue(self.rt["_rp_char_is_numeric"]("7"))
        self.assertFalse(self.rt["_rp_char_is_numeric"]("a"))
        self.assertTrue(self.rt["_rp_char_is_uppercase"]("Q"))
        self.assertFalse(self.rt["_rp_char_is_uppercase"]("q"))
        self.assertTrue(self.rt["_rp_char_is_lowercase"]("q"))
        self.assertFalse(self.rt["_rp_char_is_lowercase"]("Q"))
        self.assertFalse(self.rt["_rp_char_is_alphabetic"]("ab"))

    def test_iter_consumers(self):
        self.assertTrue(self.rt["_rp_iter_all"]([2, 4, 6], lambda x: x % 2 == 0))
        self.assertFalse(self.rt["_rp_iter_all"]([2, 3, 6], lambda x: x % 2 == 0))
        self.assertTrue(self.rt["_rp_iter_any"]([1, 3, 4], lambda x: x % 2 == 0))
        self.assertFalse(self.rt["_rp_iter_any"]([1, 3, 5], lambda x: x % 2 == 0))
        self.assertEqual(self.rt["_rp_iter_last"]([10, 20, 30]).value, 30)
        self.assertIsNone(self.rt["_rp_iter_last"]([]))
        self.assertTrue(self.rt["_rp_iter_eq"]([1, 2, None], iter([1, 2, None])))
        self.assertFalse(self.rt["_rp_iter_eq"]([1, 2], [1, 2, 3]))
        self.assertFalse(self.rt["_rp_iter_eq"]([1, 2], [1, 9]))
        seen = []
        self.rt["_rp_iter_for_each"]([1, 2, 3], lambda x: seen.append(x * 10))
        self.assertEqual(seen, [10, 20, 30])

    def test_nth_on_iterators_and_env_args(self):
        nth = self.rt["_rp_nth"]
        it = self.rt["_rp_iter"]([10, 20, 30])
        self.assertEqual(nth(it, 1).value, 20)
        self.assertEqual(nth(it, 0).value, 30)
        self.assertIsNone(nth(it, 0))
        with mock.patch.object(sys, "argv", ["prog", "first", "second"]):
            args_it = self.rt["_rp_iter"](self.rt["_rp_env_args"]())
            self.assertEqual(nth(args_it, 1).value, "first")
            self.assertIsNone(nth(args_it, 5))

    def test_vec_dedup_drain_extend(self):
        v = [1, 2, 2, 3, 2, 2, 2, 1]
        self.rt["_rp_vec_dedup"](v)
        self.assertEqual(v, [1, 2, 3, 2, 1])

        v2 = [10, 20, 30, 40, 50]
        drained = self.rt["_rp_vec_drain"](v2, 1, 4)
        self.assertEqual(drained, [20, 30, 40])
        self.assertEqual(v2, [10, 50])

        all_drained = self.rt["_rp_vec_drain"](v2, None, None)
        self.assertEqual(all_drained, [10, 50])
        self.assertEqual(v2, [])

        self.rt["_rp_vec_extend"](v2, (x for x in [7, 8, 9]))
        self.assertEqual(v2, [7, 8, 9])

    def test_set_helpers_and_debug(self):
        s = self.rt["_rp_collect_set"]([1, 2, 2, 3])
        self.assertIsInstance(s, set)
        self.assertTrue(self.rt["_rp_set_contains"](s, 2))
        self.assertFalse(self.rt["_rp_set_contains"](s, 99))
        self.assertTrue(self.rt["_rp_set_insert"](s, 4))
        self.assertFalse(self.rt["_rp_set_insert"](s, 4))
        self.assertEqual(self.rt["_rp_debug"](set()), "{}")
        self.assertEqual(self.rt["_rp_debug"]({"only"}), '{"only"}')

    def test_parse_int_general_ranges(self):
        parse = self.rt["_rp_parse_int"]
        self.assertEqual(parse("255", bits=8, signed=False).value, 255)
        self.assertIsInstance(parse("256", bits=8, signed=False), self.Err)
        self.assertIsInstance(parse("-1", bits=8, signed=False), self.Err)

        self.assertEqual(parse("-128", bits=8, signed=True).value, -128)
        self.assertEqual(parse("127", bits=8, signed=True).value, 127)
        self.assertIsInstance(parse("-129", bits=8, signed=True), self.Err)
        self.assertIsInstance(parse("128", bits=8, signed=True), self.Err)

        self.assertEqual(parse("+42", bits=32, signed=True).value, 42)
        self.assertEqual(parse(str((1 << 64) - 1), bits=64, signed=False).value, (1 << 64) - 1)
        self.assertIsInstance(parse(str(1 << 64), bits=64, signed=False), self.Err)
        self.assertIsInstance(parse("²", bits=64, signed=True), self.Err)
        self.assertIsInstance(parse("", bits=64, signed=True), self.Err)
        self.assertIsInstance(parse("-", bits=64, signed=True), self.Err)
        self.assertEqual(self.rt["_rp_parse_i64"]("-42").value, -42)
        self.assertIsInstance(self.rt["_rp_parse_i64"](str(1 << 63)), self.Err)

    def test_io_error_class_and_helpers(self):
        IoErr = self.rt["_RpIoError"]
        mk = self.rt["_rp_io_error"]

        e_os = mk(OSError(2, "No such file or directory"))
        self.assertIsInstance(e_os, IoErr)
        self.assertEqual(e_os.raw_os_error(), 2)
        self.assertEqual(str(e_os), "No such file or directory (os error 2)")
        self.assertEqual(e_os.to_string(), str(e_os))
        self.assertIn("IoError", repr(e_os))

        e_msg = mk("custom failure")
        self.assertIsNone(e_msg.raw_os_error())
        self.assertEqual(str(e_msg), "custom failure")

        self.assertIs(mk(e_msg), e_msg)

        res = self.rt["_rp_file_open"]("__definitely_missing_rp_file__")
        self.assertIsInstance(res, self.Err)
        self.assertIsInstance(res.value, IoErr)
        self.assertIsNotNone(res.value.raw_os_error())

    def test_flush_and_expect(self):
        flush = self.rt["_rp_flush"]
        expect = self.rt["_rp_expect"]

        class _GoodStream:
            def __init__(self):
                self.flushed = False
            def flush(self):
                self.flushed = True

        class _BadStream:
            def flush(self):
                raise OSError(32, "Broken pipe")

        gs = _GoodStream()
        self.assertIsInstance(flush(gs), self.Ok)
        self.assertTrue(gs.flushed)

        r_bad = flush(_BadStream())
        self.assertIsInstance(r_bad, self.Err)
        self.assertIsInstance(r_bad.value, self.rt["_RpIoError"])
        self.assertEqual(r_bad.value.raw_os_error(), 32)

        self.assertEqual(expect(self.Some(7), "boom"), 7)
        self.assertEqual(expect(self.Ok("ok"), "boom"), "ok")

        err_buf = io.StringIO()
        with mock.patch.object(sys, "stderr", err_buf):
            with self.assertRaises(SystemExit) as ctx_none:
                expect(None, "missing item")
        self.assertEqual(ctx_none.exception.code, 101)
        self.assertIn("missing item", err_buf.getvalue())

        err_buf2 = io.StringIO()
        with mock.patch.object(sys, "stderr", err_buf2):
            with self.assertRaises(SystemExit) as ctx_err:
                expect(self.Err("disk full"), "write failed")
        self.assertEqual(ctx_err.exception.code, 101)
        self.assertIn('write failed: "disk full"', err_buf2.getvalue())

    def test_mut_string_box_writeback_end_to_end(self):
        import subprocess
        from rustinpeace.cli import _compile

        with tempfile.TemporaryDirectory() as td:
            data_path = os.path.join(td, "in.txt")
            with open(data_path, "w", encoding="utf-8", newline="") as f:
                f.write("hello world")
            escaped = data_path.replace("\\", "\\\\")
            src = f'''
use std::fs::File;
use std::io::Read;
fn main() {{
    let mut f = File::open("{escaped}").unwrap();
    let mut buf = String::new();
    let n = f.read_to_string(&mut buf).unwrap();
    println!("{{}}:{{}}", n, buf);
}}
'''
            py = _compile(src, "<mut_str>")
            out_py = os.path.join(td, "prog.py")
            with open(out_py, "w", encoding="utf-8") as f:
                f.write(py)
            proc = subprocess.run([sys.executable, out_py], capture_output=True, encoding="utf-8", check=True)
            self.assertEqual(proc.stdout, "11:hello world\n")


class TestRuntimeWave9Fixes(unittest.TestCase):
    def setUp(self):
        self.rt = load_runtime()

    def test_float_div_and_mod_by_zero(self):
        import math
        fdiv = self.rt["_rp_fdiv"]
        fmod = self.rt["_rp_fmod"]
        self.assertEqual(fdiv(1.0, 0.0), float("inf"))
        self.assertEqual(fdiv(-1.0, 0.0), float("-inf"))
        self.assertEqual(fdiv(1.0, -0.0), float("-inf"))
        self.assertEqual(fdiv(-1.0, -0.0), float("inf"))
        self.assertTrue(math.isnan(fdiv(0.0, 0.0)))
        self.assertTrue(math.isnan(fdiv(-0.0, 0.0)))
        self.assertEqual(fdiv(7.0, 2.0), 3.5)
        self.assertTrue(math.isnan(fmod(1.0, 0.0)))
        self.assertAlmostEqual(fmod(-5.5, 2.0), -1.5)

    def test_float_div_zero_and_utf8_len_end_to_end(self):
        import subprocess
        from rustinpeace.cli import _compile

        src = '''
fn main() {
    let a: f64 = 1.0 / 0.0;
    let b: f64 = -1.0 / 0.0;
    let c: f64 = 0.0 / 0.0;
    println!("{} {} {}", a, b, c);
    let s = "你好world";
    println!("{} {}", s.len(), s.chars().count());
}
'''
        py = _compile(src, "<wave9>")
        with tempfile.TemporaryDirectory() as td:
            out_py = os.path.join(td, "prog.py")
            with open(out_py, "w", encoding="utf-8") as f:
                f.write(py)
            proc = subprocess.run([sys.executable, out_py], capture_output=True, encoding="utf-8", check=True)
            self.assertEqual(proc.stdout, "inf -inf NaN\n11 7\n")

    def test_map_get_helper(self):
        get = self.rt["_rp_map_get"]
        m = {"a": 10, "b": 20}
        self.assertEqual(get(m, "a").value, 10)
        self.assertIsNone(get(m, "missing"))

    def test_wrap_and_sat_int_helpers(self):
        wrap = self.rt["_rp_wrap_int"]
        sat = self.rt["_rp_sat_int"]
        self.assertEqual(wrap((1 << 63) - 1 + 1, 64, True), -(1 << 63))
        self.assertEqual(wrap(-(1 << 63) - 1, 64, True), (1 << 63) - 1)
        self.assertEqual(wrap(255 + 2, 8, False), 1)
        self.assertEqual(wrap(127 + 1, 8, True), -128)
        self.assertEqual(wrap(0 - 1, 8, False), 255)
        self.assertEqual(sat((1 << 63) + 99, 64, True), (1 << 63) - 1)
        self.assertEqual(sat(-(1 << 63) - 99, 64, True), -(1 << 63))
        self.assertEqual(sat(250 + 20, 8, False), 255)
        self.assertEqual(sat(5 - 20, 8, False), 0)

    def test_wrap_and_sat_all_widths_and_cast_codegen(self):
        from rustinpeace import ast_nodes as A
        from rustinpeace.codegen import CodeGen

        wrap = self.rt["_rp_wrap_int"]
        sat = self.rt["_rp_sat_int"]
        cases = [
            (8, False, 0, 255),
            (8, True, -128, 127),
            (32, False, 0, (1 << 32) - 1),
            (32, True, -(1 << 31), (1 << 31) - 1),
            (64, False, 0, (1 << 64) - 1),
            (64, True, -(1 << 63), (1 << 63) - 1),
        ]
        for bits, signed, lo, hi in cases:
            self.assertEqual(wrap(hi + 1, bits, signed), lo)
            self.assertEqual(wrap(lo - 1, bits, signed), hi)
            self.assertEqual(sat(hi + 5, bits, signed), hi)
            self.assertEqual(sat(lo - 5, bits, signed), lo)

        cg = CodeGen(A.Program(items=[]), "<w13>")
        expr = A.IntLit(300)
        expr.ty = "i64"
        cast_u8 = A.Cast(expr=expr, ty="u8")
        self.assertEqual(cg.gen_cast(cast_u8), "_rp_wrap_int(300, 8, False)")
        cast_i32 = A.Cast(expr=expr, ty="i32")
        self.assertEqual(cg.gen_cast(cast_i32), "_rp_wrap_int(300, 32, True)")
        fl = A.FloatLit(1.0)
        fl.ty = "f32"
        fr = A.FloatLit(0.0)
        fr.ty = "f32"
        self.assertEqual(cg.gen_binary(A.Binary(op="/", left=fl, right=fr)),
                         "_rp_f32(_rp_fdiv(_rp_f32(1.0), _rp_f32(0.0)))")
        fl.ty = fr.ty = "f64"
        self.assertEqual(cg.gen_binary(A.Binary(op="/", left=fl, right=fr)), "_rp_fdiv(1.0, 0.0)")

    def test_codegen_hir_parity(self):
        from rustinpeace.lexer import lex
        from rustinpeace.parser import Parser
        from rustinpeace.checker import Checker
        from rustinpeace.codegen import CodeGen

        src = '''
#[derive(Copy, Clone)]
struct Point { x: i64, y: i64 }

const OFFSET: i64 = 10;

enum Color {
    Red,
    Rgb(i64, i64, i64),
}

use Color::*;

fn main() {
    let p = Point { x: 1, y: 2 };
    let q = p;
    let c = Rgb(p.x + OFFSET, q.y, 0);
    match c {
        Color::Red => println!("red"),
        Color::Rgb(r, g, b) => println!("{} {} {}", r, g, b),
    }
}
'''
        prog = Parser(lex(src)).parse_program()
        chk = Checker(prog)
        chk.check()
        self.assertEqual(chk.errors, [])
        hir = chk.build_hir()
        out_ast = CodeGen(prog, "<hir>").gen()
        out_hir = CodeGen(prog, "<hir>", hir=hir).gen()
        self.assertEqual(out_hir, out_ast)
        cg_hir = CodeGen(prog, "<hir>", hir=hir)
        self.assertIn("Point", cg_hir.copy_types)
        self.assertEqual(cg_hir.consts["OFFSET"], 10)

    def test_box_new_lowering_codegen(self):
        from rustinpeace import ast_nodes as A
        from rustinpeace.codegen import CodeGen
        prog = A.Program(items=[])
        cg = CodeGen(prog, "<box>")
        call = A.Call(callee=A.Path(parts=["Box", "new"]), args=[A.IntLit(42)])
        call.call_kind = "box_new"
        self.assertEqual(cg.gen_call(call), "42")
        unwrap_call = A.Call(callee=A.Path(parts=["Box", "into_inner"]), args=[A.IntLit(7)])
        unwrap_call.call_kind = "box_into_inner"
        self.assertEqual(cg.gen_call(unwrap_call), "7")

    def test_iter_once_and_mem_swap_and_at_pattern(self):
        from rustinpeace import ast_nodes as A
        from rustinpeace.codegen import CodeGen

        it = self.rt["_rp_iter_once"](99)
        self.assertIsInstance(it, self.rt["_RpIterBase"])
        self.assertEqual(it.next().value, 99)
        self.assertIsNone(it.next())
        self.assertEqual(list(self.rt["_rp_iter_once"]("x")), ["x"])

        prog = A.Program(items=[])
        cg = CodeGen(prog, "<w11>")
        cg.push_scope()
        cg.declare("a")
        cg.declare("b")
        cg.declare("self")
        swap_locals = A.Call(
            callee=A.Path(parts=["mem", "swap"]),
            args=[A.Unary("&mut", A.Ident("a")), A.Unary("&mut", A.Ident("b"))],
        )
        swap_locals.call_kind = "mem_swap"
        self.assertEqual(cg.gen_call(swap_locals), "None")
        self.assertIn("[0], ", cg.lines[-1])
        self.assertIn("] = ", cg.lines[-1])

        idx_place = A.Index(
            recv=A.Field(recv=A.Ident("self"), name="stack"),
            index=A.IntLit(0),
        )
        field_place = A.Field(recv=A.Ident("self"), name="curr")
        cg.lines.clear()
        swap_idx = A.Call(
            callee=A.Path(parts=["mem", "swap"]),
            args=[A.Unary("&mut", idx_place), A.Unary("&mut", field_place)],
        )
        swap_idx.call_kind = "mem_swap"
        self.assertEqual(cg.gen_call(swap_idx), "None")
        emitted = "\n".join(cg.lines)
        self.assertEqual(emitted.count("_rp_index_ref(self.stack, 0,"), 1)
        self.assertEqual(emitted.count("_RpAttrRef(self, 'curr')"), 1)

        pat = A.PatIdent(name="leaf")
        pat.subpat = A.PatPath(parts=["Some"], sub=[A.PatWild()])
        cond, binds = cg.gen_pattern(pat, "_m")
        self.assertEqual(cond, "isinstance(_m, _RpSome)")
        self.assertEqual(binds[0].node.name, "leaf")
        self.assertEqual(binds[0].value, "_m")


if __name__ == "__main__":
    unittest.main()
