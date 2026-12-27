"""Ownership transfers at jumps, iterator boundaries and pattern scopes."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import CompileError, check_source


def programs():
    """Generate small programs from independent edge and data-flow choices."""
    start = "let mut x=1; let y=2; let mut r=&x; let flag=y>0;"
    read = 'println!("{}", r);'
    for loop in ("loop", "for n in 0..3", "while flag", "while let Some(n)=Some(1)"):
        for jump in ("break", "continue", "return"):
            for destination in ("header", "exit"):
                for replace in (False, True):
                    # One path jumps past the unconditional replacement. A
                    # write to x conflicts only if that edge can reach a read
                    # before the next replacement of r.
                    before = read if destination == "header" else ""
                    after = read if destination == "exit" else ""
                    branch = ("r=&y;" if replace else "") + "x=3;" + jump + ";"
                    body = before + "if flag {" + branch + "} r=&y; break;"
                    conflict = (jump == "break" and after) or (
                        jump == "continue" and (before or (loop != "loop" and after)))
                    yield start + loop + "{" + body + "}" + after, (
                        "E0506" if conflict and not replace else None)

    # Exit requirements also reach the operands of enclosing expressions.
    for expr in (
        'if {x=3;flag} {break;}',
        'match flag {true if {x=3;true}=>break,_=>{}}',
        'let t=({x=3;0},if flag {break;}else{1});',
        'let Some(z)=({x=3;Some(1)})else{break;};',
        'if flag {let r=1; x=3; break;}',
        'loop {x=3;break;} if flag {break;}',
    ):
        yield start + "loop {" + expr + " r=&y;}" + read, "E0506"
    yield start + "x=3;loop {r=&y;break;}" + read, None
    yield start + "x=3;while flag {r=&y;break;}" + read, "E0506"
    yield start + "while *r>0 {x=3;break;}", None
    yield start + "loop {" + read + "let t=4;r=&t;break;}", None
    yield start + "loop {let t=4;r=&t;let t=3;break;}" + read, "E0597"
    yield start + "loop {" + read + "let t=4;r=&t;let t=3;continue;}", "E0597"

    seq = "let mut v=vec![1,2]; let mut r=&0;"
    for source in ("&v", "v.iter()", "v.iter().take(1)", "v.iter().enumerate()", "&mut v"):
        pat = "(_, a)" if "enumerate" in source else "a"
        begin = seq + "for " + pat + " in " + source + " {"
        error = "E0499" if source == "&mut v" else "E0502"
        yield begin + "v.push(3);break;}", None
        yield begin + "v.push(3);continue;}", error
        yield begin + "r=a;break;}v.push(3);" + read, error
        yield begin + "r=a;}" + read + "v.push(3);", None
    yield seq + "let it=v.iter(); for a in it {v.push(3);}", "E0502"
    yield seq + "{let mut it=v.iter();for a in &mut it {r=a;}}" + read, None
    yield seq + "for a in &vec![1,2] {r=a;}" + read, "E0716"
    yield seq + "for ref a in v {r=a;break;}" + read, "E0716"
    yield seq + "for a in v {r=&a;}" + read, "E0597"
    yield seq + "while let Some(a)=v.pop(){r=&a;}" + read, "E0597"
    yield seq + "if let Some(a)=v.pop(){r=&a;}" + read, "E0597"
    yield seq + "match v.pop(){Some(a)=>{r=&a;},None=>{}}" + read, "E0597"
    yield seq + "for a in v.drain(..){v.push(a);break;}", "E0499"
    yield seq + "let d=v.drain(..);let d=0;v.push(3);", "E0499"
    yield seq + "let d=v.drain(..);drop(d);v.push(3);", None


class LoopOwnershipTests(unittest.TestCase):
    def test_edge_matrix(self):
        for body, expected in programs():
            with self.subTest(body=body):
                source = "fn main(){" + body + "}"
                if expected is None:
                    compile(check_source(source).emit_python(), "<loop>", "exec")
                else:
                    with self.assertRaises(CompileError) as caught:
                        check_source(source)
                    errors = getattr(caught.exception, "errors", [caught.exception])
                    self.assertEqual({e.code for e in errors}, {expected})

    @unittest.skipUnless(shutil.which("rustc"), "rustc unavailable")
    def test_reference_diagnostics(self):
        # Each function occupies a distinct source line. Check the entire
        # matrix in one invocation without linking or running the programs.
        lines, expected = [], {}
        for i, (body, code) in enumerate(programs(), 1):
            lines.append(f"fn probe_{i}(){{{body}}}")
            if code:
                expected[i] = code
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                ["rustc", "--edition=2021", "--emit=metadata", "--crate-type=lib",
                 "--error-format=json", "-Awarnings", "-"],
                input="\n".join(lines), cwd=directory, text=True,
                capture_output=True, timeout=60)
        actual = {}
        for line in result.stderr.splitlines():
            diagnostic = json.loads(line)
            if diagnostic["level"] != "error":
                continue
            for span in diagnostic["spans"]:
                if span["is_primary"]:
                    self.assertIsNotNone(diagnostic["code"], diagnostic)
                    while span.get("expansion"):
                        span = span["expansion"]["span"]
                    self.assertEqual(span["file_name"], "<anon>")
                    actual[span["line_start"]] = diagnostic["code"]["code"]
        self.assertEqual(actual, expected)

    def test_rebinding_does_not_change_the_earlier_borrow(self):
        source = """
            fn main() {
                let mut x = 5;
                let mut r = &x;
                let values = vec![8, 13];
                for (i, n) in values.iter().enumerate() {
                    println!("{}", r);
                    r = n;
                    x += 1;
                    if i == 0 { continue; }
                    break;
                }
                println!("{} {}", r, x);
            }
        """
        for release in (False, True):
            code = check_source(source, release=release).emit_python()
            run = subprocess.run([sys.executable, "-I", "-S", "-"], input=code,
                                 capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual(run.stdout.splitlines(), ["5", "8", "13 7"])
