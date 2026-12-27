"""Offline, source-pinned native comparisons for Python-related Rust modules.

Supply a directory with the six unpacked crates (see docs/PYTHON_PORTS.md).
Only the verified files below are copied to an isolated temporary build tree.
No cargo build scripts, proc macros or external dependencies are loaded.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile

SOURCES = {
    "rustpython-common-0.6.0": {
        "binascii": "4d0179cff3b1980d5aa3f9d3c4004582979146cc130b9745f7ae68a0389c4bb1",
    },
    "ruff_python_stdlib-0.0.25": {
        "builtins": "721582b97d28dc1c81ebfff1055f73c055e8ad8033baa2775eea54b8dcbaf2ed",
        "keyword": "d35d18cf42bcfd525b0dbcea2d31241035a644366e1b07b1615dd9d4d7e38893",
        "logging": "e4a031f166f7ce492649260d141766fb499c878c2ea3614564e90f60d9946fc0",
        "path": "4750ab5c0486a51bcffd7efa6e1e7844be2ca8fe3a832f4b6cae51e80f3f0863",
        "str": "1935d86cce8120c59db3cbc5064f18f2301fb78f86e01e48c117c88d8b044ce4",
        "typing": "0af87051bbcba56b88d13966ae6d46c917fc0a429ac392eec7512a79cd1a11ab",
    },
    "textwrap-0.16.4": {
        "line_ending": "bb77497272039fa8439c695b23c718cca9a819f09c1ec2eb53a36da0457e640f",
        "indentation": "74117876236a023e5c45c74bfec3318a857983680e49a0c9151f99c094e3c4ee",
    },
    "difflib-0.4.0": {
        "utils": "9ef8aa4219e856745dec81849453ae3ff7edba6a16f470d1a4ba65eb498b1044",
    },
}

# 1-based inclusive lines. Exclude the two functions that need external
# dependencies (crc32fast and base64) and the corresponding imports.
BINASCII = ((12, 185), (194, 353), (367, 702))

BYTE_DEMO = r"""
mod binascii;
use binascii::*;

fn main() {
    let mut args = std::env::args().skip(1);
    let op = args.next().unwrap_or_default();
    if op.is_empty() {
        println!("usage: binascii_demo <hex|unhex|crc|base64-decode|qp|unqp|uu|unuu> <text> ...");
        return;
    }
    for input in args {
        let b = input.as_bytes();
        match op.as_str() {
            "hex" => println!("{}", String::from_utf8(hexlify(b, None, 0)).unwrap()),
            "unhex" => println!("{:?}", unhexlify(b)),
            "crc" => println!("{}", crc_hqx(b, 65535)),
            "base64-decode" => println!("{:?}", a2b_base64(b, true)),
            "qp" => println!("{}", String::from_utf8(b2a_qp(b, true, true, false)).unwrap()),
            "unqp" => println!("{:?}", a2b_qp(b, false)),
            "uu" => println!("{:?}", b2a_uu(b, false)),
            "unuu" => println!("{:?}", a2b_uu(b)),
            _ => { println!("unknown operation"); return; }
        }
    }
}
"""

BYTE_CLIENT = r"""
mod binascii;
use binascii::*;
fn check(b: &[u8]) {
    println!("{:?}", hexlify(b, None, 0));
    for n in [-3isize, -1, 0, 1, 2, 9] {
        println!("{:?}", hexlify(b, Some(b':'), n));
    }
    println!("{:?}", unhexlify(b));
    println!("{}", crc_hqx(b, 65535));
    println!("{:?}", a2b_uu(b));
    for flag in [false, true] {
        println!("{:?}", a2b_base64(b, flag));
        println!("{:?}", b2a_uu(b, flag));
        println!("{:?}", a2b_qp(b, flag));
        for tabs in [false, true] {
            for text in [false, true] {
                println!("{:?}", b2a_qp(b, tabs, text, flag));
            }
        }
    }
}
"""

TEXT_CLIENT = r"""
extern crate alloc;
mod indentation;
mod line_ending;
mod utils;
fn check(s: &str) {
    let n = s.len();
    println!("{:?}", line_ending::NonEmptyLines(s).collect::<Vec<_>>());
    println!("{:?}", indentation::dedent(s));
    println!("{:?}", indentation::indent(s, "// "));
    println!("{} {}", utils::count_leading(s, ' '), utils::str_with_similar_chars('!', n));
    println!("{} {}", utils::format_range_unified(0, n), utils::format_range_context(n, 2*n));
    println!("{}", utils::calculate_ratio(n, 2*n));
}
"""

RUFF_CLIENT = r"""
mod builtins;
mod keyword;
mod logging;
mod path;
mod str;
mod typing;
fn check(s: &str) {
    println!("{} {}", keyword::is_keyword(s), path::is_module_file(std::path::Path::new(s)));
    println!("{} {} {} {}", str::is_lowercase(s), str::is_uppercase(s),
             str::is_cased_lowercase(s), str::is_cased_uppercase(s));
    println!("{:?}", logging::LoggingLevel::from_attribute(s));
    println!("{} {:?} {}", typing::is_typed_dict(&["typing", s]),
             typing::simple_magic_return_type(s), typing::is_standard_library_generic(&["typing", s]));
    for v in [9u8, 10, 11, 13, 14, 15] {
        println!("{} {} {:?}", builtins::is_python_builtin(s, v, true),
                 builtins::is_exception(s, v), builtins::version_builtin_was_added(s));
    }
}
fn inventory() {
    for v in [9u8, 10, 11, 13, 14, 15] {
        for notebook in [false, true] {
            println!("{:?}", builtins::python_builtins(v, notebook).collect::<Vec<_>>());
        }
        println!("{:?}", builtins::python_magic_globals(v).collect::<Vec<_>>());
    }
}
"""


PACKAGES = {
    "shlex-1.1.0": ("cdc548ec58d7bcee2494dcab1de5996cdfc748622d685e1cf74a50d54edbdf34",
                    "1a3880eb7688af89736e52de8deac316698e664b8b1b64f80c346bf79b18f8b8"),
    "shell-words-1.1.1": ("d018c5f50842202d615d71d5d909162410c6f4b38c0b4602c41a4f5bd7116fc1",
                          "dabd20b4ebd5a4f248f98748346f6fe8fefd3c645f47eb6d91ed86ee5ac0180e"),
}

MANIFEST = """[package]
name = "word-parsers"
version = "0.1.0"
edition = "2021"

[dependencies]
lexer = { package = "shlex", path = "shlex-1.1.0", default-features = false }
words = { package = "shell-words", path = "shell-words-1.1.1", default-features = false }

[features]
default = ["std"]
std = ["lexer/std", "words/std"]
"""

WORD_CLIENT = r"""// Compare two tokenizers on text. Never execute the input or their output.
fn main() {
    for input in std::env::args().skip(1) {
        let s = input.as_str();
        println!("shlex       {:?}", lexer::split(s));
        println!("shell-words {:?}", words::split(s));
        println!("quote       {:?} {:?}", lexer::quote(s), words::quote(s));
        println!("join        {:?} {:?}", lexer::join(["demo", s]), words::join(["demo", s]));
    }
}
"""


def word_inputs(seed, count):
    rng = random.Random(seed)
    cases = ["", "one two", "a 'b c'", 'a "b c"', "a\\", "a#b", "a #b\nc", "猫 β",
             "\\\n", "'unterminated", 'a"b', 'a""b', "\t", "\r\n", "🦊", "x\\ y", "ab'cd'"]
    cases += ["".join(rng.choices("a bZ\\'\"\n\t#=β界🦊", k=rng.randrange(48))) for _ in range(count)]
    return list(dict.fromkeys(cases))


def cases(seed, count):
    rng = random.Random(seed)
    data = [b"", b"0", b"aB", b"01afcD", b"xy", b"==", b"====", b"QQ==", b"YWJj",
            b"A=BC", b"ab+c/", b"#86)C\n", b" \r\n", b"a_=\r\n=af=0G", b"\xff\x00\x01",
            b"a" * 75 + b" \n", b"a" * 76, b"a" * 77, bytes(range(256))]
    data += [bytes(rng.randrange(256) for _ in range(rng.randrange(100))) for _ in range(count)]
    text = ["", " ", "A", "ab", "αΩ", "  é\n\t猫", "\r\n\n", " x\n  y\n", "  中\n  文",
            "def", "class", "None", "await", "match", "len", "aiter", "EncodingWarning",
            "ExceptionGroup", "PythonFinalizationError", "ImportCycleError", "get_ipython",
            "pkg/__init__.py", "__main__.pyi", "debug", "warning", "List", "TypedDict", "__int__"]
    text += ["".join(rng.choices("abZ \n\t\rβ界🦊", k=rng.randrange(32))) for _ in range(count)]
    strings = [json.dumps(s, ensure_ascii=False) for s in dict.fromkeys(text)]
    yield "binary", BYTE_CLIENT, ["&" + str(list(b)) for b in dict.fromkeys(data)]
    yield "text", TEXT_CLIENT, strings
    yield "ruff", RUFF_CLIENT, strings


def prepare_words(source, work):
    (work / "src").mkdir()
    (work / "src/main.rs").write_text(WORD_CLIENT, encoding="utf-8")
    (work / "Cargo.toml").write_text(MANIFEST, encoding="utf-8")
    for package, hashes in PACKAGES.items():
        for path, digest in zip(("Cargo.toml", "src/lib.rs"), hashes):
            raw = (source / package / path).read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError(f"unexpected source digest for {package}/{path}")
            dest = work / package / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw)


def prepare(source, work, binary_only=False):
    for package, files in SOURCES.items():
        for name, digest in files.items():
            if binary_only and name != "binascii":
                continue
            path = source / package / "src" / (name + ".rs")
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError(f"unexpected source digest for {path}")
            if name == "binascii":
                lines = raw.splitlines(keepends=True)
                raw = b"".join(b"".join(lines[a-1:b]) for a, b in BINASCII)
            (work / path.name).write_bytes(raw)


def build_demo(source, work, output):
    from rustinpeace.compiler import compile_file
    prepare(source, work, binary_only=True)
    main_rs = work / "binascii_demo.rs"
    main_rs.write_text(BYTE_DEMO, encoding="utf-8")
    compiled = compile_file(main_rs)
    output.mkdir(parents=True, exist_ok=True)
    for path in (main_rs, work / "binascii.rs"):
        (output / path.name).write_bytes(path.read_bytes())
    script = output / "binascii_demo.py"
    script.write_text(compiled, encoding="utf-8")
    print(script)


def execute(cmd, work):
    proc = subprocess.run(cmd, cwd=work, capture_output=True, timeout=120)
    if proc.returncode or proc.stderr:
        raise RuntimeError(f"{cmd} exited {proc.returncode}\n{proc.stderr.decode(errors='replace')[:1600]}")
    return proc.stdout.replace(b"\r\n", b"\n")


def compare(work, name, client, args, release):
    from rustinpeace.compiler import check_project, compile_file
    from rustinpeace.project import resolve_project
    if name.startswith("words"):
        flags = [] if name == "words" else ["--no-default-features"]
        mode = ["--release"] if release else []
        subprocess.run(["cargo", "build", "--offline", "--quiet", *flags, *mode],
                       cwd=work, capture_output=True, timeout=120, check=True)
        native = work / "target" / ("release" if release else "debug") / "word-parsers"
        if sys.platform == "win32":
            native = native.with_suffix(".exe")
        project = resolve_project(work, defaults=not flags)
        compiled = check_project(project, release=release).emit_python()
        return verify(work, compiled, native, args, len(args))
    source = work / (name + ".rs")
    calls = "".join(f"    check({s});\n" for s in args)
    if name == "ruff":
        calls += "    inventory();\n"
    source.write_text(client + "\nfn main() {\n" + calls + "}\n", encoding="utf-8")
    native = work / (name + ".exe")
    execute(["rustc", "--edition=2021", "-Awarnings", source, "-o", native]
            + (["-O"] if release else []), work)
    return verify(work, compile_file(source, release=release), native, [], len(args))


def verify(work, compiled, native, args, inputs):
    expected = execute([native, *args], work)
    if not expected:
        raise ValueError("empty reference output")
    script = work / "consumer.py"
    script.write_text(compiled, encoding="utf-8")
    actual = execute([sys.executable, "-IS", "-X", "utf8", script, *args], work)
    if actual != expected:
        from itertools import zip_longest
        for i, (a, b) in enumerate(zip_longest(expected.splitlines(), actual.splitlines()), 1):
            if a != b:
                raise AssertionError(f"line {i}: rustc {a!r}, Python {b!r}")
        raise AssertionError("different line endings")
    return {"inputs": inputs, "stdout_sha256": hashlib.sha256(actual).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--compiler", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--seed", type=int, default=72931)
    parser.add_argument("--count", type=int, default=32)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--build-binascii", type=Path, metavar="OUT",
                        help="only build a standalone RustPython byte transform demo in OUT")
    opts = parser.parse_args()
    sys.path.insert(0, str(opts.compiler.resolve()))
    results = {}
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory).resolve()
        if opts.build_binascii:
            build_demo(opts.directory, work, opts.build_binascii)
            return 0
        prepare(opts.directory, work)
        prepare_words(opts.directory, work)
        words = word_inputs(opts.seed, opts.count)
        programs = [*cases(opts.seed, opts.count), ("words", None, words), ("words-no-std", None, words)]
        for name, client, args in programs:
            for release in (False, True):
                label = name + ("-release" if release else "-debug")
                try:
                    result = compare(work, name, client, args, release)
                except (RuntimeError, ValueError, AssertionError) as exc:
                    result = {"error": str(exc)}
                except Exception as exc:
                    from rustinpeace.diagnostics import CompileError, render_all
                    if not isinstance(exc, CompileError):
                        raise
                    result = {"error": render_all(exc, "", "")[:1800]}
                print(label, result, flush=True)
                results[label] = result
    if opts.report:
        opts.report.write_text(json.dumps({"seed": opts.seed, "count": opts.count, "results": results},
                                          ensure_ascii=False, indent=2), encoding="utf-8")
    return int(any("error" in r for r in results.values()))


if __name__ == "__main__":
    sys.exit(main())
