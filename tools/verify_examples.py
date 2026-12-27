"""Verify the Rust By Example snapshots against an installed rust-docs tree."""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path
import re
import subprocess


DIRECTORY = Path(__file__).resolve().parents[1] / "corpus" / "rust-by-example"
BLOCKS = re.compile(r'<pre class="playground"><code class="language-rust([^"]*)">(.*?)</code></pre>', re.S)


def extract(text, block):
    """Read one 1-based playground block, including lines hidden by mdBook."""
    blocks = BLOCKS.findall(text)
    if not 1 <= block <= len(blocks):
        raise ValueError(f"missing playground block {block}")
    flags, body = blocks[block - 1]
    if "edition2021" not in flags.split():
        raise ValueError("expected edition 2021")
    return html.unescape(re.sub(r"</?span\b[^>]*>", "", body))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, help="path to rust-docs html/rust-by-example")
    root = parser.parse_args().directory
    if root is None:
        sysroot = subprocess.check_output(["rustc", "--print", "sysroot"], text=True).strip()
        root = Path(sysroot) / "share/doc/rust/html/rust-by-example"
    if not root.is_dir():
        parser.error(f"Rust By Example not found at {root}")
    cases = json.loads((DIRECTORY / "cases.json").read_text(encoding="utf-8"))
    failures = 0
    for name, case in cases.items():
        try:
            page = (root / case["page"]).read_text(encoding="utf-8")
            source = extract(page, case["block"])
            if source != (DIRECTORY / name).read_text(encoding="utf-8"):
                raise ValueError("source differs")
        except (OSError, ValueError) as exc:
            print(f"{name}: {exc}")
            failures += 1
    print(f"{len(cases) - failures}/{len(cases)} sources match Rust By Example")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
