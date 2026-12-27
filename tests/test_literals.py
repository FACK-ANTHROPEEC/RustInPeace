"""Regression tests for source spelling, decoding and diagnostic positions."""
import unittest

from rustinpeace.compiler import check_source
from rustinpeace.diagnostics import CompileError
from rustinpeace.lexer import lex


class SourceTokens(unittest.TestCase):
    def test_string_spelling_and_value_are_distinct(self):
        source = r'"\x41\u{1f_40d}" r##"a"#\nb"##'
        first, second, _ = lex(source, "strings.rs")
        self.assertEqual(first.value, "A\U0001f40d")
        self.assertEqual(second.value, r'a"#\nb')
        self.assertEqual(first.text + " " + second.text, source)
        self.assertEqual(second.span.file, "strings.rs")
        self.assertEqual(second.end_col, len(source) + 1)

    def test_continuation_nested_comments_and_crlf(self):
        source = '\ufeff/* 1 /* 2 */ 1 */\r\n"left\\\r\n   right" tail'
        token, tail, _ = lex(source)
        self.assertEqual(token.value, "leftright")
        self.assertEqual((token.line, token.end_line, tail.line, tail.col), (2, 3, 3, 11))

    def test_hex_float_suffix_and_tuple_indices(self):
        tokens = lex("0xf32 0x_ff_u8 1e2_0 8f32 pair.1.0")
        self.assertEqual([t.value for t in tokens[:4]], [0xf32, 255, 1e20, 8.0])
        self.assertEqual([t.kind for t in tokens[4:-1]], ["IDENT", ".", "INT", ".", "INT"])

    def test_invalid_escapes_are_source_diagnostics(self):
        for spelling in (r"\x", r"\xFF", r"\u12", r"\u{}", r"\u{_1}",
                         r"\u{D800}", r"\u{110000}", r"\u{0000000}", r"\u{zz}"):
            with self.subTest(spelling=spelling), self.assertRaises(CompileError) as ctx:
                lex('  "' + spelling + '"', 'bad.rs')
            self.assertEqual((ctx.exception.span.file, ctx.exception.span.col), ("bad.rs", 4))

    def test_unclosed_sources_have_diagnostic_codes(self):
        for source, code in (('r##"bad"#', "E0748"), ('"bad', "E0765"),
                             ('/* a /* b */', "E0758"), ('0x_', "E0768")):
            with self.subTest(source=source), self.assertRaises(CompileError) as ctx:
                lex(source, "bad.rs")
            self.assertEqual(ctx.exception.code, code)

    def test_bad_numbers_never_leak_host_exceptions(self):
        for number in ("0x", "0o78", "0b2", "1e+", "1.25u16", "999bad", "9" * 5000):
            with self.subTest(number=number[:16]), self.assertRaises(CompileError):
                check_source("fn main() { let n = " + number + "; }")

    def test_explicit_suffix_is_not_refined_by_later_assignment(self):
        with self.assertRaises(CompileError) as ctx:
            check_source("fn main() { let n = 7i32; let value: u8 = n; }")
        self.assertEqual(ctx.exception.code, "E0308")
        check_source("fn main() { let n = 7; let value: u8 = n; }")
