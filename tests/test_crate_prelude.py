"""Differential checks of source-level library availability and aliases."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rustinpeace import CompileError, check_file, check_source


class CratePreludeTests(unittest.TestCase):
    def library(self, source, code=None, *, child=None):
        with tempfile.TemporaryDirectory() as dirname:
            root = Path(dirname)
            path = root / "lib.rs"
            path.write_text(source, encoding="utf-8")
            if child is not None:
                (root / "task.rs").write_text(child, encoding="utf-8")
            if shutil.which("rustc"):
                result = subprocess.run(
                    ["rustc", "--edition=2021", "--crate-type=lib", "--emit=metadata",
                     "-Awarnings", "lib.rs"], cwd=root, capture_output=True, timeout=30)
                self.assertEqual(result.returncode == 0, code is None, result.stderr.decode())
            if code is not None:
                with self.assertRaises(CompileError) as caught:
                    check_file(path, require_main=False)
                if code:
                    self.assertEqual(caught.exception.code, code, caught.exception.title)
                return
            return check_file(path, require_main=False).emit_python()

    def test_core_paths_nested_aliases_and_runtime(self):
        source = """
            #![no_std]
            extern crate std as host;
            extern crate alloc as storage;
            use ::core as basics;
            use basics::cmp::{min, max};
            use storage::vec::Vec as Batch;
            pub fn clip(xs: Batch<i32>) -> Batch<i32> {
                let mut out = Batch::new();
                for x in xs {
                    out.push(max(2, min(6, x)));
                }
                out
            }
            fn main() {
                let values = storage::vec![9, 4, 1];
                host::println!("{:?}", clip(values));
            }
        """
        script = self.library(source)
        run = subprocess.run([sys.executable, "-I", "-S", "-"], input=script,
                             text=True, capture_output=True, timeout=10)
        self.assertEqual((run.returncode, run.stdout, run.stderr), (0, "[6, 4, 2]\n", ""))

    def test_extern_declarations_visible_in_child_files(self):
        self.library("""
            #![no_std]
            mod task;
            extern crate alloc as heap;
            pub fn collect() -> heap::vec::Vec<i32> { task::build(3) }
        """, child="""
            use heap::{vec, vec::Vec};
            pub fn build(x: i32) -> Vec<i32> { vec![x, 2] }
        """)

    def test_prelude_choice_applies_to_file_tree(self):
        parent = "#![no_std] mod task; extern crate alloc; use alloc::vec::Vec;"
        self.library(parent, "E0412", child="pub fn build() -> Vec<i32> { Vec::new() }")
        self.library(parent, child="use super::Vec; pub fn build() -> Vec<i32> { Vec::new() }")
        self.library("#![no_std] extern crate std; pub fn f() { let _ = String::new(); }", "E0433")
        self.library("#![no_std] extern crate std; pub fn f() { println!(\"x\"); }", "")

    def test_traits_and_inherent_impls_have_different_visibility(self):
        self.library("#![no_std] fn f(v: &[i32]) { let _ = v.to_vec(); }", "E0599")
        self.library("#![no_std] extern crate alloc as _; fn f(v: &[i32]) { let _ = v.to_vec(); }")
        head = "#![no_std] extern crate alloc; "
        body = "fn f(n: i32) -> usize { n.to_string().len() }"
        self.library(head + body, "E0599")
        self.library(head + "use alloc::string::ToString as _; " + body)
        self.library("""
            #![no_std]
            struct Token(i32);
            impl Token { fn to_string(&self) -> i32 { self.0 } }
            fn f(n: Token) -> i32 { n.to_string() }
        """)

    def test_origin_survives_library_and_module_aliases(self):
        for case in [
            "use core::vec::Vec;",
            "use ::std::fs::File;",
            "use alloc::boxed::Box;",
            "extern crate alloc as a; use alloc::vec::Vec;",
            "extern crate alloc; use alloc::vec::{self, Vec}; fn f(){let _: Vec<i32> = vec![1];}",
            "extern crate alloc; use alloc::collections as c; use c::HashMap;",
            "extern crate alloc; mod inner { pub use alloc::collections as tree; } "
            "use inner::tree; fn f() { let _ = tree::HashSet::<u8>::new(); }",
            "extern crate alloc; use alloc::collections::*; fn f(){let _=HashMap::<i32,i32>::new();}",
            "extern crate alloc; fn f(){let _=alloc::collections::HashSet::<i32>::new();}",
            "fn f(){let _=::core::env::args();}",
            "fn f(){let _=::core::vec![1, 2];}",
        ]:
            with self.subTest(case=case):
                self.library("#![no_std] " + case, "")

    def test_core_prelude_and_scoped_macros(self):
        self.library("""
            #![no_std]
            #[macro_use] extern crate alloc;
            use alloc::collections::*;
            pub fn bump<T: core::clone::Clone>(n: T) -> ::core::option::Option<T> {
                Some(n.clone())
            }
            pub fn run(n: i32) -> i32 {
                let mut pending = VecDeque::new();
                pending.push_back(n);
                let data = vec![pending.pop_front().unwrap()];
                match bump(data[0]) {
                    core::option::Option::Some(v) => v,
                    core::option::Option::None => 0,
                }
            }
        """)
        self.library("""
            #![no_std]
            extern crate alloc;
            fn f() { { use alloc::vec; let _ = vec![1]; } let _ = vec![2]; }
        """, "")

    def test_cfg_selects_prelude_per_compilation(self):
        source = """
            #![cfg_attr(not(feature = "host"), no_std)]
            pub fn build() -> String { String::new() }
        """
        with self.assertRaises(CompileError) as error:
            check_source(source, require_main=False)
        self.assertEqual(error.exception.code, "E0412")
        check_source(source, require_main=False, features=["host"]).emit_python()
