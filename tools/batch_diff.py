#!/usr/bin/env python3
"""Generate many bounded Rust functions and compare their tagged results with rustc.

Every seed identifies one function and one call. Programs group calls from the
same family. Reproduce a single observation with --show SEED. See docs/BLIND.md.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import random
import re
import sys
import tempfile

if __package__:
    from . import blind
else:
    import blind


PRELUDE = {
    "arithmetic": "",
    "widths": "",
    "loops": "",
    "patterns": "enum Item { Empty, Single(i32), Pair { left: i32, right: i32 } }",
    "iterator": "",
    "vector": "",
    "counts": "use std::collections::BTreeMap;",
    "generic": "fn flip<A,B>(pair: (A,B)) -> (B,A) { (pair.1, pair.0) }",
    "references": "fn add(x: &mut i32, delta: i32) { *x += delta; }",
    "text": "",
}
FAMILIES = tuple(PRELUDE)


def expression(rng, depth):
    if not depth:
        return rng.choice(("a", "b", str(rng.randint(-20, 20))))
    op = rng.choice(("+", "-", "*", "%", "/", "^", "&", "|", "<", "=="))
    left = expression(rng, depth - 1)
    if op in ("%", "/"):
        right = str(rng.randint(1, 13))
    elif op == "*":
        right = str(rng.randint(-4, 4))
    else:
        right = expression(rng, depth - 1)
    if op in ("<", "=="):
        return f"(if {left} {op} {right} {{ a }} else {{ b }})"
    return f"({left} {op} {right})"


def body(family, rng):
    limit = rng.randint(2, 12)
    k = rng.randint(1, 9)
    op = rng.choice(("+", "-", "^", "|"))
    if family == "arithmetic":
        return expression(rng, rng.randint(2, 5))
    if family == "widths":
        ty = rng.choice(("u8", "i8", "i16", "u16", "u32", "i32"))
        methods = rng.choices(("wrapping_add", "wrapping_sub", "wrapping_mul"), k=4)
        result = f"(a as {ty})"
        for method in methods:
            arg = rng.choice(("b", str(rng.randint(-70000, 70000))))
            result += f".{method}(({arg}i32) as {ty})" if arg != "b" else f".{method}(b as {ty})"
        return result + " as i32"
    if family == "loops":
        test = rng.choice(("==", "!=", "<", ">="))
        return f"""let mut i = 0;
    let mut total = a;
    while i < {limit} {{
        i += 1;
        if i % {k} {test} 1 {{ continue; }}
        for j in 0..{k} {{
            if j + i > {limit} {{ break; }}
            total = total {op} (b + j * i);
        }}
    }}
    total"""
    if family == "patterns":
        arms = ["Item::Empty", "Item::Single(b)", "Item::Pair { left: a, right: b }"]
        rng.shuffle(arms)
        return f"""let item = if a > {k} {{ {arms[0]} }} else if b < 0 {{ {arms[1]} }} else {{ {arms[2]} }};
    match item {{
        Item::Single(x) if x < {limit} => x * {k},
        Item::Single(x) => x {op} a,
        Item::Pair {{ left: x, right: y }} => x {op} (y * {k}),
        Item::Empty => -b,
    }}"""
    if family == "generic":
        return f"""let pair = flip(([a, b, {k}], a < b));
    let (values, flag) = flip(pair);
    let i = if flag {{ {rng.randrange(3)} }} else {{ {rng.randrange(3)} }};
    values[i] {op} values[{rng.randrange(3)}] * {limit}"""
    if family == "references":
        return f"""let mut values = [a, b, {k}];
    for i in 0..{limit} {{
        let index = (i + {k}) % 3;
        let previous = values[(index + 1) % 3];
        add(&mut values[index], previous {op} (i as i32));
    }}
    values[0] + values[1] * 3 - values[2]"""
    if family == "text":
        chars = "aé文Z日🦀üλ"
        initial = "".join(rng.choices(chars, k=limit))
        return f"""let mut word = String::from("{initial}");
    for i in 0..{k} {{
        if (i + a) % 3 == 0 {{ word.pop(); }} else {{ word.push('{rng.choice(chars)}'); }}
    }}
    let mut n = b;
    for c in word.chars() {{ n += (c as i32) % {limit}; }}
    n {op} (word.len() as i32)"""
    values = [rng.randint(-20, 20) for _ in range(limit)]
    if family == "vector":
        return f"""let mut data = vec!{values};
    data.push(a);
    data.sort();
    data.dedup();
    let last = data.pop().unwrap();
    let mut n = b;
    for i in 0..data.len() {{ n = n {op} (data[i] * ((i as i32) + 1)); }}
    n + last * {k}"""
    if family == "counts":
        return f"""let mut m: BTreeMap<i32, i32> = BTreeMap::new();
    for x in {values} {{
        *m.entry(x % {k}).or_default() += x {op} a;
    }}
    let mut result = b;
    for (key, value) in m {{ result += key * value; }}
    result"""
    if family == "iterator":
        adapters = rng.sample([f".map(|x| x {op} a)", f".take({k})", f".skip({rng.randrange(3)})",
                               f".filter(|x| *x % {limit} != 0)",
                               ".enumerate().map(|(i,x)| x + i as i32)",
                               ".filter_map(|x| if x < 0 { None } else { Some(x) })"], 4)
        return f"vec!{values}.into_iter(){''.join(adapters)}.fold(b, |acc,x| acc + x)"
    raise ValueError(family)


def program(seeds):
    family = FAMILIES[seeds[0] % len(FAMILIES)]
    definitions, calls = [PRELUDE[family]], []
    for seed in seeds:
        if FAMILIES[seed % len(FAMILIES)] != family:
            raise ValueError("a program may contain only one family")
        rng = random.Random(seed)
        a, b = rng.randint(-100, 100), rng.randint(-100, 100)
        definitions.append(f"fn f{seed}(a: i32, b: i32) -> i32 {{\n    {body(family, rng)}\n}}")
        calls.append(f'    println!("{seed} {{}}", f{seed}({a}, {b}));')
    return "\n".join([*definitions, "fn main() {", *calls, "}", ""])


def groups(start, count, width):
    by_family = defaultdict(list)
    for seed in range(start, start + count):
        by_family[FAMILIES[seed % len(FAMILIES)]].append(seed)
    for family, seeds in by_family.items():
        for i in range(0, len(seeds), width):
            yield family, seeds[i:i + width]


def parse(result, seeds):
    """A tagged line is required for every seed, in stable call order."""
    lines = result["stdout"].splitlines(keepends=True)
    if result["stderr"] or len(lines) != len(seeds):
        return None
    values = {}
    for seed, line in zip(seeds, lines):
        match = re.fullmatch(fr"{seed} (-?[0-9]+)\n", line)
        if not match:
            return None
        values[seed] = match[1]
    return values


def evaluate(artifact, seeds, oracle):
    if "script" not in artifact:
        return artifact, {}
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp).resolve() / "program.py"
        script.write_bytes(artifact["script"].encode())
        result = blind.execute([sys.executable, "-I", "-S", script], tmp)
    if result.get("timeout"):
        return {"status": "runtime_timeout"}, {}
    if result["exit"]:
        return dict(status="runtime_error", result=result), {}
    actual = parse(result, seeds)
    if actual is None:
        return dict(status="malformed_output", result=result), {}
    return {"status": "pass" if actual == oracle else "output_mismatch"}, actual


def check(out, rustc, batch):
    checks, valid = [], []
    for group in batch:
        source = (out / group["file"]).read_bytes()
        if blind.digest(source) != group["sha256"]:
            raise ValueError("generated source changed")
        ref = blind.reference(rustc, "2021", source.decode())
        row = dict(file=group["file"], family=group["family"], rustc=ref,
                   inputs=[dict(seed=seed) for seed in group["seeds"]])
        checks.append(row)
        if ref["status"] == "valid":
            oracle = parse(ref["result"], group["seeds"])
            if oracle is not None:
                valid.append((row, source.decode(), group["seeds"], oracle))
                for item in row["inputs"]:
                    item["rustc"] = oracle[item["seed"]]
                continue
            ref["status"] = "malformed_output"
        for name in blind.VERSIONS:
            row[name] = {"status": "unscored"}
            for item in row["inputs"]:
                item[name] = "unscored"
    if valid:
        for name in blind.VERSIONS:
            artifacts = blind.compile_batch(out / f"{name}.pyz", [item[1] for item in valid])
            for i, (row, _, seeds, oracle) in enumerate(valid):
                row[name], values = evaluate(artifacts[i], seeds, oracle)
                for item in row["inputs"]:
                    if not values:
                        item[name] = "blocked_by_" + row[name]["status"]
                    else:
                        val = values[item["seed"]]
                        item[name + "_value"] = val
                        item[name] = "pass" if val == item["rustc"] else "output_mismatch"
    return checks


def summarize(rows):
    versions = blind.VERSIONS
    programs = {name: Counter(row[name]["status"] for row in rows) for name in ("rustc", *versions)}
    inputs = [item for row in rows for item in row["inputs"]]
    observations = {name: Counter(item[name] for item in inputs) for name in versions}
    gains, losses = [], []
    families = defaultdict(Counter)
    for row in rows:
        counts = families[row["family"]]
        counts["programs"] += 1
        for item in row["inputs"]:
            counts["inputs"] += 1
            counts["native"] += "rustc" in item
            before, after = (item[name] == "pass" for name in versions)
            counts["baseline"] += before
            counts["candidate"] += after
            if before != after:
                (gains if after else losses).append(item["seed"])
    return dict(program_count=len(rows), input_count=len(inputs), programs=programs,
                native_inputs=sum("rustc" in item for item in inputs), observations=observations,
                by_family=families, gained_seeds=gains, regressed_seeds=losses)


def run(options):
    out = options.out.resolve()
    rustc, version, _ = blind.toolchain()
    out.mkdir(parents=True, exist_ok=False)
    archives = {}
    for name in blind.VERSIONS:
        data = getattr(options, name).read_bytes()
        archives[name] = blind.digest(data)
        (out / f"{name}.pyz").write_bytes(data)
    programs = []
    for i, (family, seeds) in enumerate(groups(options.seed, options.count, options.width)):
        source = program(seeds).encode()
        filename = f"batch{i:04d}.rs"
        (out / filename).write_bytes(source)
        programs.append(dict(file=filename, family=family, seeds=seeds, sha256=blind.digest(source)))
    manifest = dict(rustc=version, python=sys.version, archives=archives,
                    generator=blind.digest(Path(__file__).read_bytes()), harness=blind.tool_hash(False),
                    seed=options.seed, count=options.count, width=options.width, programs=programs)
    payload = blind.json_bytes(manifest)
    (out / "manifest.json").write_bytes(payload)
    print(f"Frozen {len(programs)} programs and {options.count} calls. SHA-256 {blind.digest(payload)}", flush=True)
    rows = []
    batches = [programs[i:i + 5] for i in range(0, len(programs), 5)]
    with (out / "results.jsonl").open("xb") as stream, ThreadPoolExecutor(max_workers=options.jobs) as pool:
        for chunk in pool.map(lambda batch: check(out, rustc, batch), batches):
            for row in chunk:
                stream.write((json.dumps(row, sort_keys=True) + "\n").encode())
                rows.append(row)
            stream.flush()
            print(f"{len(rows)}/{len(programs)} programs", flush=True)
    report = summarize(rows)
    report["manifest_sha256"] = blind.digest(payload)
    report["results_sha256"] = blind.digest((out / "results.jsonl").read_bytes())
    (out / "report.json").write_bytes(blind.json_bytes(report))
    print(blind.json_bytes({k: v for k, v in report.items() if not k.endswith("_seeds")}).decode())
    return int(report["observations"]["candidate"]["pass"] != options.count)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=810000)
    parser.add_argument("--count", type=int, default=10000)
    parser.add_argument("--width", type=int, default=50)
    parser.add_argument("--show", type=int, metavar="SEED")
    parser.add_argument("--out", type=Path, default=Path("target/batch-diff"))
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--candidate", type=Path)
    parser.add_argument("-j", "--jobs", type=int, default=3)
    options = parser.parse_args(argv)
    if options.show is not None and options.show >= 0:
        sys.stdout.write(program([options.show]))
        return 0
    if not options.baseline or not options.candidate:
        parser.error("provide --baseline and --candidate or use --show SEED")
    if options.seed < 0 or min(options.count, options.width, options.jobs) < 1:
        parser.error("choose a nonnegative seed and positive count, width and jobs")
    try:
        return run(options)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
