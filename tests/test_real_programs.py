"""End-to-end integration tests running fresh, realistic Rust programs."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rustinpeace.cli import _compile


def _run_rust(source: str) -> str:
    """Compile `source` to Python, execute it in a clean subprocess, return stdout."""
    py = _compile(source, filename="<real_program>")
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "prog.py"
        out.write_text(py, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(out)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=10,
            check=False,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"runtime failed (rc={proc.returncode}):\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return proc.stdout


class RealProgramsTests(unittest.TestCase):
    def test_char_frequency_btreemap(self):
        src = (
            "use std::collections::BTreeMap;\n"
            "\n"
            "fn main() {\n"
            '    let text = "abracadabra";\n'
            "    let mut counts = BTreeMap::new();\n"
            "    for c in text.chars() {\n"
            "        let slot = counts.entry(c).or_insert(0);\n"
            "        *slot += 1;\n"
            "    }\n"
            "    for (k, v) in &counts {\n"
            '        println!("{}:{}", k, v);\n'
            "    }\n"
            "}\n"
        )
        self.assertEqual(_run_rust(src), "a:5\nb:2\nc:1\nd:1\nr:2\n")

    def test_dedup_and_sort_hashset(self):
        src = (
            "use std::collections::HashSet;\n"
            "\n"
            "fn main() {\n"
            "    let nums = vec![5, 3, 5, 1, 3, 9, 1, 2];\n"
            "    let seen: HashSet<_> = nums.iter().copied().collect();\n"
            "    let mut unique: Vec<i64> = seen.into_iter().collect();\n"
            "    unique.sort_unstable();\n"
            '    println!("{:?}", unique);\n'
            "}\n"
        )
        self.assertEqual(_run_rust(src), "[1, 2, 3, 5, 9]\n")

    def test_arithmetic_evaluator_enum_match_result(self):
        src = (
            "enum Op {\n"
            "    Add(i64, i64),\n"
            "    Sub(i64, i64),\n"
            "    Mul(i64, i64),\n"
            "    Div(i64, i64),\n"
            "}\n"
            "\n"
            "fn eval(op: Op) -> Result<i64, String> {\n"
            "    match op {\n"
            "        Op::Add(a, b) => Ok(a + b),\n"
            "        Op::Sub(a, b) => Ok(a - b),\n"
            "        Op::Mul(a, b) => Ok(a * b),\n"
            "        Op::Div(a, b) => {\n"
            "            if b == 0 {\n"
            '                Err(String::from("division by zero"))\n'
            "            } else {\n"
            "                Ok(a / b)\n"
            "            }\n"
            "        }\n"
            "    }\n"
            "}\n"
            "\n"
            "fn main() {\n"
            "    let r1 = eval(Op::Add(10, 7)).unwrap();\n"
            "    let r2 = eval(Op::Sub(20, 6)).unwrap();\n"
            "    let r3 = eval(Op::Mul(3, 9)).unwrap();\n"
            "    let r4 = eval(Op::Div(42, 6)).unwrap();\n"
            '    println!("{} {} {} {}", r1, r2, r3, r4);\n'
            "    match eval(Op::Div(1, 0)) {\n"
            '        Ok(v) => println!("ok={}", v),\n'
            '        Err(e) => println!("err={}", e),\n'
            "    }\n"
            "}\n"
        )
        self.assertEqual(_run_rust(src), "17 14 27 7\nerr=division by zero\n")

    def test_text_stats_split_filter_map_collect(self):
        src = (
            "fn main() {\n"
            '    let line = "alpha,  ,beta,gamma,,delta";\n'
            '    let words: Vec<String> = line.split(",")\n'
            "        .map(|s| s.trim().to_string())\n"
            "        .filter(|s| s.len() > 0)\n"
            "        .collect();\n"
            "    let total_chars: usize = words.iter().map(|w| w.len()).sum();\n"
            '    println!("count={} chars={}", words.len(), total_chars);\n'
            "}\n"
        )
        self.assertEqual(_run_rust(src), "count=4 chars=19\n")

    def test_ascii_caesar_shift_char_methods(self):
        src = (
            "fn shift_in(alpha: &str, c: char, shift: i64) -> char {\n"
            "    let mut i: i64 = 0;\n"
            "    let mut found: i64 = -1;\n"
            "    for a in alpha.chars() {\n"
            "        if a == c {\n"
            "            found = i;\n"
            "        }\n"
            "        i += 1;\n"
            "    }\n"
            "    if found < 0 {\n"
            "        return c;\n"
            "    }\n"
            "    let target = (found + shift) % 26;\n"
            "    let mut j: i64 = 0;\n"
            "    for a in alpha.chars() {\n"
            "        if j == target {\n"
            "            return a;\n"
            "        }\n"
            "        j += 1;\n"
            "    }\n"
            "    c\n"
            "}\n"
            "\n"
            "fn shift_char(c: char, shift: i64) -> char {\n"
            "    if c.is_alphabetic() {\n"
            "        if c.is_uppercase() {\n"
            '            shift_in("ABCDEFGHIJKLMNOPQRSTUVWXYZ", c, shift)\n'
            "        } else {\n"
            '            shift_in("abcdefghijklmnopqrstuvwxyz", c, shift)\n'
            "        }\n"
            "    } else {\n"
            "        c\n"
            "    }\n"
            "}\n"
            "\n"
            "fn main() {\n"
            '    let input = "Hello, Rust!";\n'
            "    let encoded: String = input.chars().map(|c| shift_char(c, 3)).collect::<String>();\n"
            '    println!("{}", encoded);\n'
            "}\n"
        )
        self.assertEqual(_run_rust(src), "Khoor, Uxvw!\n")


if __name__ == "__main__":
    unittest.main()
