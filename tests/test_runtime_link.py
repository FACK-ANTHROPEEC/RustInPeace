"""Properties of the standalone runtime linker."""
import ast
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from rustinpeace.compiler import compile_source
from rustinpeace.runtime_source import RUNTIME, _runtime_index, link_runtime


class RuntimeLinkTests(unittest.TestCase):
    def isolated(self, source, *args):
        with tempfile.TemporaryDirectory() as root:
            script = Path(root) / "out.py"
            script.write_bytes(source.encode("utf-8"))
            return subprocess.run([sys.executable, "-I", "-S", str(script), *args], cwd=root,
                                  capture_output=True, timeout=15)

    def test_no_runtime_in_scalar_identity_library(self):
        py = compile_source("pub fn identity(x: u32) -> u32 { x }", require_main=False)
        self.assertIn("def identity(", py)
        self.assertNotIn("import ", py)
        self.assertNotIn("_rp_init_stdio", py)

    def test_literal_macros_skip_formatting(self):
        py = compile_source(r'''fn main() {
    print!("{{"); println!("π}}"); eprint!("{{"); eprintln!("}}");
    let x = format!("{{x}}"); assert!(x == "{x}");
}''')
        self.assertNotIn("def _rp_fmt", py)
        self.assertNotIn("_RpSome", py)
        result = self.isolated(py)
        self.assertEqual((result.returncode, result.stdout, result.stderr),
                         (0, "{π}\n".encode(), b"{}\n"))

    def test_only_transitive_dependencies(self):
        body = "def f(x):\n    return _rp_iadd_w(x, 1, 8, True)\n"
        py = link_runtime(body)
        self.assertIn("def _rp_panic(", py)
        self.assertIn("class _RpPanic", py)
        self.assertIn("_RP_OVERFLOW = _rp_os.", py)
        self.assertNotIn("_rp_map_get", py)
        self.assertNotIn("import copy", py)
        self.assertIn("_RP_OVERFLOW = False", link_runtime(body, release=True))
        self.assertEqual(link_runtime(body), py)
        self.assertLess(len(py), len(RUNTIME) // 4)

    def test_all_definitions_safe_to_link_individually(self):
        index = _runtime_index()
        # All references in the runtime must be explicit, including helpers
        # mentioned only from exception handlers or rarely reached branches.
        for name in index:
            with self.subTest(name=name):
                tree = ast.parse(link_runtime(name + "\n"))
                top = {getattr(item, "name", None) for item in tree.body}
                top.update(item.targets[0].id for item in tree.body if isinstance(item, ast.Assign))
                top.update(item.names[0].asname for item in tree.body if isinstance(item, ast.Import))
                refs = {node.id for node in ast.walk(tree)
                        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)}
                self.assertFalse((refs & index.keys()) - top)

    def test_result_main_and_test_driver(self):
        py = compile_source('fn main() -> Result<(), String> { Err(String::from("oops")) }')
        result = self.isolated(py)
        self.assertEqual((result.returncode, result.stderr), (1, b'Error: "oops"\n'))
        py = compile_source('#[test] #[should_panic] fn example() { panic!("yes"); }', test=True)
        result = self.isolated(py, "--exact", "example")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"1 passed", result.stdout)
