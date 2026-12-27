"""Limits are compilation diagnostics, even before the backend runs."""
import io
import unittest
from unittest.mock import patch

from rustinpeace.compiler import check_source, compile_source
from rustinpeace.const_eval import ConstEvaluator
from rustinpeace.diagnostics import CompileError
from rustinpeace.lexer import lex
from rustinpeace.macro_expand import MacroExpander
from rustinpeace.runtime import _RpFile


class CompilerLimitTests(unittest.TestCase):
    def test_nesting_does_not_leak_python_recursion_error(self):
        for expr in ["(" * 1200 + "1" + ")" * 1200, "1+" * 1800 + "1"]:
            source = "fn main() { let n = " + expr + "; }"
            with self.assertRaisesRegex(CompileError, "recursion limit") as cm:
                check_source(source, "deep.rs")
            self.assertEqual(cm.exception.sources["deep.rs"], source)
            self.assertEqual(cm.exception.span.file, "deep.rs")

    def test_nested_const_repeat_counts_all_elements(self):
        with patch.object(ConstEvaluator, "MAX_ARRAY", 64):
            check_source("const A: [[i32;8];8] = [[1;8];8];", require_main=False)
            with self.assertRaisesRegex(CompileError, "aggregate is too large") as cm:
                check_source("const A: [[i32;9];8] = [[1;9];8];", require_main=False)
            self.assertEqual(cm.exception.code, "E0080")

    def test_large_const_repeat_keeps_script_small(self):
        source = "const A: [[u8;32];256] = [[9;32];256]; fn main() { let x = A; }"
        script = compile_source(source)
        self.assertIn("range(256)", script)
        self.assertLess(len(script), 4096)

    def test_macro_transcription_budget_is_shared(self):
        text = """
            macro_rules! words { ($($x:expr),*) => { $($x + $x +)* 0 } }
            fn main() { let x = words!(1, 2); let y = words!(3, 4); }
        """
        tokens = lex(text, "many.rs")
        MacroExpander(max_tokens=18).expand_tokens(tokens)
        with self.assertRaisesRegex(CompileError, "token limit") as cm:
            MacroExpander(max_tokens=17).expand_tokens(tokens)
        self.assertEqual(cm.exception.span.file, "many.rs")

    def test_recursive_type_only_overflows_when_used(self):
        decl = "struct Chain<T> { value: T, next: Option<Box<Chain<Vec<T>>>> }"
        check_source(decl, require_main=False)
        with self.assertRaises(CompileError) as cm:
            check_source(decl + " fn consume(v: Chain<i32>) {}", require_main=False)
        self.assertEqual(cm.exception.code, "E0320")
        check_source(decl.replace("Chain<Vec<T>>", "Chain<T>") +
                     " fn consume(v: Chain<i32>) {}", require_main=False)

    def test_file_scope_closes_once_and_borrow_does_not_close(self):
        source = """
            use std::fs::File;
            use std::io::BufReader;
            fn peek(_: &File) {}
            fn read() -> std::io::Result<()> {
                let file = File::open("ignored")?;
                peek(&file);
                let owned = BufReader::new(file);
                drop(owned);
                println!("done");
                Ok(())
            }
            fn main() { read().unwrap(); }
        """
        script = compile_source(source)
        stream = io.BytesIO()
        seen = []
        # Keep the file wrapper alive beyond main so Python garbage collection
        # cannot mask a missing Rust destructor.
        namespace = {"__name__": "test_module"}
        exec(script, namespace)
        owner = namespace["_RpFile"](stream)
        namespace["_rp_file_open"] = lambda *_: namespace["_RpOk"](owner)
        namespace["peek"] = lambda _: seen.append(stream.closed)
        namespace["print"] = lambda *_args, **_kw: seen.append(stream.closed)
        namespace["main"]()
        self.assertEqual(seen, [False, True])
        self.assertTrue(stream.closed)

    def test_file_close_error_is_ignored_by_drop(self):
        stream = io.BytesIO()
        handle = _RpFile(stream)
        with patch.object(stream, "close", side_effect=OSError("ignored")):
            handle.close()
        handle.close()
        self.assertTrue(stream.closed)
