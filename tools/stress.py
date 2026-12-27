"""Mutate one Rust token at a time and exercise the front end and diagnostics.

No generated Python is run. This looks for crashes, invalid output and broken
diagnostics. Use differential.py and parity.py to check language semantics.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import sys
import traceback
import warnings

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from rustinpeace.compiler import check_source
from rustinpeace.hir import validate_hir
from rustinpeace.inspection import inspect_cfg, inspect_hir
from rustinpeace.diagnostics import CompileError, diagnostics_to_list, render_all
from rustinpeace.lexer import lex

REPLACEMENTS = (
    "", "", "", "()", "_", "0", "1", "&", "&mut ", "*", "false", "Some",
    "None", "Self", "String", "u8", "return", "?", ";", "-", "{}", "x",
    "::", "!", "|", "ref ",
)


def corpus():
    for folder in ("tests/parity", "examples"):
        for path in sorted((ROOT / folder).glob("*.rs")):
            text = path.read_text(encoding="utf-8")
            if len(text) > 2500:
                continue
            starts = [0] + [i + 1 for i, c in enumerate(text) if c == "\n"]
            try:
                tokens = lex(text)
            except CompileError:
                continue
            spans = [(starts[t.line - 1] + t.col - 1,
                      starts[t.end_line - 1] + t.end_col - 1)
                     for t in tokens if t.kind != "EOF"]
            if spans:
                yield path.name, text, spans


def mutate(examples, seed):
    rng = random.Random(seed)
    path, text, spans = rng.choice(examples)
    start, end = rng.choice(spans)
    a, b = rng.choice(spans)
    replacement = rng.choice((*REPLACEMENTS, text[a:b], text[a:b], text[start:end] * 2))
    return path, text[:start] + replacement + text[end:]


def exercise(path, source):
    try:
        unit = check_source(source, path)
        problems = validate_hir(unit.hir)
        if problems:
            raise AssertionError(problems)
        json.dumps(inspect_cfg(unit))
        json.dumps(inspect_hir(unit))
        unit.emit_python()
    except CompileError as error:
        if "internal codegen error" in error.title:
            raise
        json.dumps(diagnostics_to_list(error, source, path, error.sources))
        render_all(error, source, path, error.sources)
        return "diagnosed"
    return "compiled"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seed", type=int, default=7777, help="first mutation seed")
    ap.add_argument("--count", type=int, default=2000, help="number of consecutive seeds")
    ap.add_argument("--show", type=int, metavar="SEED", help="print one mutated input and exit")
    args = ap.parse_args(argv)
    if args.count < 1:
        ap.error("--count must be positive")
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    examples = list(corpus())
    if args.show is not None:
        print(mutate(examples, args.show)[1], end="")
        return 0
    counts = Counter()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        for seed in range(args.seed, args.seed + args.count):
            path, source = mutate(examples, seed)
            try:
                counts[exercise(path, source)] += 1
            except Exception:  # A crash is a failure. Preserve the exact reproducer.
                folder = ROOT / "target" / "stress"
                folder.mkdir(parents=True, exist_ok=True)
                repro = folder / f"{seed}-{path}"
                repro.write_bytes(source.encode("utf-8"))
                repro.with_suffix(".txt").write_text(traceback.format_exc(), encoding="utf-8")
                print(f"failed seed {seed} from {path}, saved {repro}", file=sys.stderr)
                counts["crashes"] += 1
    print(f"{args.count} mutations, {counts['compiled']} compiled, "
          f"{counts['diagnosed']} diagnosed, {counts['crashes']} crashes")
    return int(bool(counts["crashes"]))


if __name__ == "__main__":
    sys.exit(main())
