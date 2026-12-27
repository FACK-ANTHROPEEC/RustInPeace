#!/usr/bin/env python3
"""Compare reproducible generated programs and repository examples to rustc.

Every seed is independent. Use --show SEED to print a reproducer, even on a
machine without rustc. Run --seed SEED --count 1 to compare it again. Failures
retain both the source and a JSON report under target/differential.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import tempfile
import textwrap
import traceback
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import parity

OUTPUT = ROOT / "target" / "differential"


def _expr(rng, depth):
    """Bounded i32 expressions. Every divisor is a positive literal."""
    if depth == 0:
        return rng.choice(["a", "b", "i", str(rng.randint(-50, 50))])
    x = _expr(rng, depth - 1)
    op = rng.choice(["+", "-", "/", "%", "*", "&", "|", "^", "!", "if"])
    if op == "!":
        return f"(!{x})"
    if op == "if":
        y = _expr(rng, depth - 1)
        test = rng.choice(["a <= b", "i % 2 == 0", "a > i && i < b", "b < 0 || a == i"])
        return f"(if {test} {{ {x} }} else {{ {y} }})"
    if op in ("/", "%"):
        return f"({x} {op} {rng.randint(1, 11)})"
    if op == "*":
        return f"({x} * {rng.randint(-4, 4)})"
    return f"({x} {op} {_expr(rng, depth - 1)})"


def _pipeline(rng):
    adapt = rng.sample([
        ".filter(|x| *x % 2 != 0)",
        f".map(|x| x + {rng.randint(-4, 6)})",
        ".map(|x| if x < 0 { -x } else { x })",
        f".take({rng.randint(1, 7)})",
        f".skip({rng.randint(0, 3)})",
        ".enumerate().map(|(i, x)| x + i as i32)",
        ".filter_map(|x| if x == 0 { None } else { Some(x) })",
        ".map(|x| { seen += 1; x + seen })",
    ], rng.randint(3, 7))
    return "\n        ".join(adapt)


def _negative(rng, seed):
    """Use one deliberate violation, with an independently checked error code."""
    name = rng.choice(["value", "total", "label", "data"])
    literal = rng.randint(0, 12)
    code, body = rng.choice([
        ("E0382", 'let X = String::from("owned"); let copy = X; println!("{X}");'),
        ("E0502", 'let mut X = vec![L]; let r = &X; X.push(3); println!("{r:?}");'),
        ("E0506", 'let mut X = L; let r = &X; X += 1; println!("{r}");'),
        ("E0499", 'let mut X = L; let a = &mut X; let b = &mut X; *a += *b;'),
        ("E0384", 'let X; if cond { X = L; } X = 2; println!("{X}");'),
        ("E0381", 'let X; if cond { X = L; } println!("{X}");'),
        ("E0308", 'let X: bool = L; println!("{X}");'),
        ("E0004", 'let X = Some(L); match X { Some(n) => println!("{n}") }'),
        ("E0716", 'let X = String::from("abc").trim(); println!("{X}");'),
    ])
    body = body.replace("X", name).replace("L", str(literal))
    return (f"//@ error: {code}\n// differential seed {seed}\nfn main() {{\n"
            f"    let cond = {literal} > 4;\n    {body}\n}}\n")


def _release(rng, seed):
    """Exercise fixed-width wraparound on values near both boundaries."""
    number = (seed - 1) // 4
    ty = ("u8", "i8", "u16", "i16", "u32", "i32", "u64", "i64",
          "u128", "i128", "usize", "isize")[number % 12]
    signed = ty[0] == "i"
    bits = 64 if ty.endswith("size") else int(ty[1:])
    limit = 1 << (bits - int(signed))
    low = -limit if signed else 0
    high = limit - 1
    values = [low, low + 1, high - 1, high, 0, 1, rng.randint(low, high)]
    factor = rng.randint(2, 31)
    inverse = "-x" if signed else "!x"
    return f"""//@ release
// differential seed {seed}
fn exercise(x: {ty}, n: {ty}) {{
    let mut y = x;
    y += n;
    y *= n;
    y -= x;
    println!("{{x}} {{}} {{}} {{}} {{}} {{y}}", x + n, x - n, x * n, {inverse});
}}
fn main() {{
    let cases: [{ty}; {len(values)}] = {values};
    for x in cases {{
        exercise(x, {factor});
    }}
}}
"""


def _ranking(rng, seed):
    """Exercise key ordering, comparator tie breaking and borrowed lookups."""
    pairs = [(rng.randint(1, 6), rng.randint(-10, 10)) for _ in range(rng.randint(3, 28))]
    threshold = rng.randint(-5, 5)
    return f"""// differential seed {seed}
use std::collections::BTreeMap;
use std::cmp::Reverse;
fn main() {{
    let mut scores: BTreeMap<i32, i32> = BTreeMap::new();
    for (id, delta) in {pairs} {{
        *scores.entry(id).or_default() += delta;
    }}
    let mut rows: Vec<(i32, i32)> = scores.into_iter().collect();
    let mut other = rows.clone();
    rows.sort_by(|a, b| b.1.cmp(&a.1).then_with(|| a.0.cmp(&b.0)));
    other.sort_by_key(|x| (Reverse(x.1), x.0));
    assert_eq!(rows, other);
    let split = rows.partition_point(|x| x.1 > {threshold});
    let top = rows.iter().max_by(|a, b| a.1.cmp(&b.1));
    println!("{{rows:?}} {{split}} {{top:?}}");
}}
"""


def generate(seed: int) -> str:
    """Generate one complete Rust 2021 program. No files or shared RNG state."""
    rng = random.Random(seed)
    if seed % 4 == 3:
        return _negative(rng, seed)
    if seed % 4 == 1:
        return _release(rng, seed)
    if seed % 8 == 2:
        return _ranking(rng, seed)
    left, right = (rng.randint(-35, 35) for _ in range(2))
    rows = [rng.randint(-32, 32) for _ in range(rng.randint(4, 11))]
    expr = _expr(rng, rng.randint(2, 5))
    adapters = _pipeline(rng)
    tokens = [str(x) for x in rows[:4]]
    if rng.choice([False, True]):
        tokens[rng.randrange(len(tokens))] = "bad"
    tokens = ", ".join(f'"{token}"' for token in tokens)
    label = rng.choice(["rust", "算法", "🦀", "naïve"])
    variant = rng.choice(["Record::Entry { x: a, y: b }", "Record::Empty"])
    body = f"""// differential seed {seed}
enum Record {{ Empty, Entry {{ x: i32, y: i32 }} }}
struct Pair {{ name: String, tag: String }}

fn mix(a: i32, b: i32, i: i32) -> i32 {{
    {expr}
}}

fn parse(words: &[&str]) -> Option<i32> {{
    let mut sum = 0;
    for token in words {{
        sum += token.parse::<i32>().ok()?;
    }}
    Some(sum)
}}

fn main() {{
    let a = {left};
    let b = {right};
    let mut items = vec!{rows};
    let mut i = 0;
    for value in &mut items {{
        *value += mix(a, b, i) % 71;
        i += 1;
    }}
    let mut seen = 0;
    let output: Vec<i32> = items.iter().copied()
        {adapters}
        .collect();
    println!("{{items:?}} {{output:?}} {{seen}}");
    let mut n = {rng.randint(1, 6)};
    let total = loop {{
        n -= 1;
        if n == 0 {{ break items.iter().copied().sum::<i32>(); }}
        if n % 2 != 0 {{ continue; }}
        items[0] += n;
    }};
    let acc: i32 = output.iter().copied().fold(total, |s, v| s + v);
    let x = match ({variant}) {{
        Record::Entry {{ x, y }} if x < y => x - y,
        Record::Entry {{ x, .. }} => x,
        Record::Empty => acc,
    }};
    let result = parse(&[{tokens}]);
    println!("{{x:+05}} {{acc:#010x}} {{result:?}}");
    let p = Pair {{ name: String::from("{label}"), tag: String::from("old") }};
    let next = Pair {{ tag: format!("{{x}}"), ..p }};
    let Pair {{ name, .. }} = next;
    println!("{{name:>6}} {{1}} {{0}} {{1}}", p.tag, next.tag);
}}
"""
    return body


def repository_cases(examples, corpus):
    """Supply inputs without editing upstream examples or corpus files."""
    if examples:
        expected = {"borrow_fail": "E0502", "ownership_fail": "E0382", "multi_error": "E0308"}
        for path in sorted((ROOT / "examples").glob("*.rs")):
            meta = parity.parse_meta(path)
            if path.stem in expected:
                meta["error"] = [expected[path.stem]]
            yield path, meta
        path = ROOT / "examples" / "readings" / "src" / "main.rs"
        for args, status in [(["10", "-2", "5", "-4"], 0), (["x"], 1), ([], 1)]:
            yield path, dict(parity.parse_meta(path), args=args, exit=status)
    if corpus:
        for path in sorted((ROOT / "corpus").rglob("*.rs")):
            meta = parity.parse_meta(path)
            if path.name == "read-entire-file.rs":
                meta["somefile"] = "line 1\n测量 🦀\n".encode("utf-8")
            if path.name == "n-queens-problem.rs":
                # The upstream program names its search function `try`, a
                # reserved keyword in editions 2018 and later.
                meta["edition"] = "2015"
            if path.name == "hash-from-two-arrays.rs":
                meta["unordered_map"] = True
            yield path, meta


def _canonical_map(text):
    """Only this corpus program prints a single map with string keys and int values."""
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("duplicate map key")
        return dict(pairs)
    data = json.loads(text, object_pairs_hook=unique)
    if not isinstance(data, dict) or any(type(v) is not int for v in data.values()):
        raise ValueError("expected string keys and integer values")
    return json.dumps(data, sort_keys=True) + ("\n" if text.endswith("\n") else "")


def check(path, meta, workdir):
    want = parity.run_rustc(path, meta, workdir)
    got = parity.run_rustinpeace(path, meta, workdir)
    if meta.get("unordered_map") and want["mode"] == got["mode"] == "run":
        want = dict(want, stdout=_canonical_map(want["stdout"]))
        got = dict(got, stdout=_canonical_map(got["stdout"]))
    return parity.compare(meta, got, want), want, got


def run_case(path, meta, workdir, *, seed=None, verbose=False):
    label = f"seed {seed}" if seed is not None else str(path.relative_to(ROOT))
    if meta["args"]:
        label += " " + " ".join(meta["args"])
    try:
        problems, want, got = check(path, meta, workdir)
    except Exception:
        problems, want, got = [traceback.format_exc()], None, None
    if not problems:
        if verbose:
            print(f"[ ok ] {label}")
        return True
    failure = Path(tempfile.mkdtemp(prefix=path.stem + "-", dir=OUTPUT))
    (failure / path.name).write_bytes(path.read_bytes())
    report = {"case": label, "seed": seed, "problems": problems, "rustc": want, "rustinpeace": got}
    (failure / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False),
                                         encoding="utf-8")
    print(f"[fail] {label}  {failure.relative_to(ROOT)}")
    print(textwrap.indent("\n".join(problems), "  "))
    return False


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=0, help="first independent seed")
    parser.add_argument("--count", type=int, default=16, help="number of generated cases")
    parser.add_argument("--show", type=int, metavar="SEED", help="print one case, then exit")
    parser.add_argument("--examples", action="store_true", help="also compare the example programs")
    parser.add_argument("--corpus", action="store_true", help="also compare the external corpus")
    parser.add_argument("--verbose", "-v", action="store_true")
    options = parser.parse_args(argv)
    if options.show is not None:
        sys.stdout.write(generate(options.show))
        return 0
    if options.seed < 0 or options.count < 0 or not (options.count or options.examples or options.corpus):
        parser.error("choose a nonnegative seed and at least one case")
    if not parity._which_rustc():
        parser.error("differential testing requires rustc on PATH")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    total = passed = 0
    with tempfile.TemporaryDirectory(dir=OUTPUT) as tmp:
        workdir = Path(tmp)
        for seed in range(options.seed, options.seed + options.count):
            path = workdir / f"seed_{seed}.rs"
            path.write_text(generate(seed), encoding="utf-8")
            passed += run_case(path, parity.parse_meta(path), workdir, seed=seed, verbose=options.verbose)
            total += 1
        for path, meta in repository_cases(options.examples, options.corpus):
            passed += run_case(path, meta, workdir, verbose=options.verbose)
            total += 1
    print(f"{passed}/{total} differential cases passed (rustc)")
    return int(passed != total)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
