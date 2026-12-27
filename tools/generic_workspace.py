"""Build a seven-package workspace from pinned local archives, then compare it with Cargo.

The compiler itself never loads this tool. Cargo is only the native reference.
See docs/GENERIC_WORKSPACE.md for inputs and scope.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import tarfile

ARCHIVES = {
    "edit-distance-2.2.2": "324d428080b707bac399325341bd61af5ded1b30f33b7c949792ca464733c2d5",
    "palindrome-0.1.1": "ad0e2dd895f762f1f48f435562f3e8f0162fb2cbc25b0ee7d3296ab0f39f0719",
    "indent-0.1.1": "d9f1a0777d972970f204fdf8ef319f1f4f8459131636d7e3c96c5d59570d0fa6",
    "bubble-sort-0.2.0": "4613b72e7a38ab399d3110e8891d85144441bb4f52e82c93d97ad25d54fb4d49",
    "queue-0.3.1": "6ff7e7fd62294a081720771513c1c1c995468a5d4e771a2928e423b88682ce48",
}

ROOT = """[package]
name = "inspect-text"
version = "0.1.0"
edition = "2021"

[workspace]
members = ["metrics"]

[dependencies]
metrics = { path = "metrics" }
layout = { package = "indent", version = "=0.1.1" }
ordering = { package = "bubble-sort", version = "=0.2.0" }
fifo = { package = "queue", version = "0.3" }

[patch.crates-io]
queue = { path = "../sources/queue-0.3.1" }
distance = { package = "edit-distance", path = "../sources/edit-distance-2.2.2" }
palindrome = { path = "../sources/palindrome-0.1.1" }
indent = { path = "../sources/indent-0.1.1" }
bubble-sort = { path = "../sources/bubble-sort-0.2.0" }
"""

LIBRARY = """[package]
name = "metrics"
version = "0.1.0"
edition = "2021"

[dependencies]
distance = { package = "edit-distance", version = "2.2" }
palindrome = "0.1"
"""

METRICS = """pub trait Score {
    type Value;
    fn score(&self, text: &str) -> Self::Value;
}

pub struct Distance<'a>(pub &'a str);

impl<'a> Score for Distance<'a> {
    type Value = usize;

    fn score(&self, text: &str) -> usize {
        distance::edit_distance(self.0, text)
    }
}

pub fn symmetry(text: &str) -> (bool, bool) {
    (palindrome::is_palindrome(text), palindrome::contains_palindrome(text))
}
"""

MAIN = """use metrics::{Distance, Score, symmetry};

fn evaluate<'a, S, V>(metric: &'a S, input: &str) -> V
where
    S: Score<Value = V> + 'a,
{
    metric.score(input)
}

fn main() {
    let mut args = std::env::args().skip(1);
    let target = args.next().unwrap_or_default();
    let metric = Distance(target.as_str());
    let mut scores = fifo::Queue::from(Vec::<usize>::new());
    scores.set_capacity(6).unwrap();
    for text in args {
        let value = evaluate(&metric, text.as_str());
        scores.force_queue(value);
        let label = layout::indent_all_with("> ", text.as_str());
        println!("{:?} {} {:?}", label, value, symmetry(text.as_str()));
    }
    println!("{:?}", ordering::bubble_sort(scores.vec()));
}
"""


def prepare(archives, output):
    from cached_crates import relative
    output.mkdir(parents=True, exist_ok=False)
    for package, checksum in ARCHIVES.items():
        path = archives / (package + ".crate")
        if hashlib.sha256(path.read_bytes()).hexdigest() != checksum:
            raise ValueError(f"unexpected archive checksum for {path}")
        with tarfile.open(path, mode="r:gz") as archive:
            for member in archive:
                if member.isdir():
                    continue
                name = relative(member, package)
                if name.name == "build.rs":
                    raise ValueError("build scripts are outside this comparison")
                target = output / "sources" / package / name
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as dest:
                    dest.write(archive.extractfile(member).read())
    client = output / "client"
    for path, text in (("Cargo.toml", ROOT), ("src/main.rs", MAIN),
                       ("metrics/Cargo.toml", LIBRARY), ("metrics/src/lib.rs", METRICS)):
        dest = client / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")
    return client


def run(args, cwd, *, binary=False):
    result = subprocess.run(args, cwd=cwd, capture_output=True, timeout=120, check=True)
    if binary and (result.stderr or not result.stdout):
        raise AssertionError(f"unexpected program output: {result.stderr[:500]!r}")
    return result.stdout.replace(b"\r\n", b"\n")


def compare(client, seed, count):
    from rustinpeace.compiler import check_project
    from rustinpeace.project import resolve_project
    run(["cargo", "generate-lockfile", "--offline"], client)
    rng = random.Random(seed)
    strings = ["", "kitten", "sitting", "racecar", "A man, a plan, a canal: Panama!",
               "  one\n\ntwo\n", "é", "e\u0301", "中间中", "🍎β🍎", "ab\r\ncd"]
    strings += ["".join(rng.choices("aABb \n\t\r-1éβ界🦊", k=rng.randrange(36))) for _ in range(count)]
    inputs = list(dict.fromkeys(strings))
    results = {}
    for release in (False, True):
        profile = "release" if release else "debug"
        run(["cargo", "build", "--offline", "--locked"] + (["--release"] if release else []), client)
        native = client / "target" / profile / ("inspect-text.exe" if sys.platform == "win32" else "inspect-text")
        unit = check_project(resolve_project(client), release=release)
        if len(unit.crates) != 7:
            raise AssertionError("unexpected dependency graph")
        script = client / (profile + ".py")
        script.write_text(unit.emit_python(), encoding="utf-8")
        digest = hashlib.sha256()
        batches = 0
        for i in range(0, len(inputs), 48):
            batch = [inputs[(i + 1) % len(inputs)], *inputs[i:i+48]]
            expected = run([native, *batch], client, binary=True)
            actual = run([sys.executable, "-IS", "-X", "utf8", script, *batch], client, binary=True)
            if actual != expected:
                raise AssertionError(f"output mismatch in {profile} at input batch {i}")
            digest.update(actual)
            batches += 1
        results[profile] = dict(batches=batches, stdout_sha256=digest.hexdigest())
    return dict(seed=seed, random_draws=count, distinct_inputs=len(inputs), results=results, archives=ARCHIVES)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archives", type=Path)
    parser.add_argument("output", type=Path, help="new directory for the project and comparison report")
    parser.add_argument("--compiler", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--seed", type=int, default=41033)
    parser.add_argument("--count", type=int, default=120)
    opts = parser.parse_args()
    client = prepare(opts.archives, opts.output.resolve())
    sys.path.insert(0, str(opts.compiler.resolve()))
    report = compare(client, opts.seed, opts.count)
    text = json.dumps(report, indent=2)
    (client.parent / "comparison.json").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
