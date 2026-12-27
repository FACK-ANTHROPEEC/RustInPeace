"""A locked graph selects versions by requesting package, including aliases."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import CompileError, check_project
from rustinpeace.project import resolve_project


REGISTRY = "registry+https://github.com/rust-lang/crates.io-index"


@unittest.skipIf(sys.version_info < (3, 11), "vendor lockfiles use tomllib")
class DirectorySourceTests(unittest.TestCase):
    def put(self, relative, text):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text.encode())
        return path

    def library(self, folder, name, version, payload, code, dependencies=""):
        header = f'[package]\nname="{name}"\nversion="{version}"\nedition="2021"\n'
        paths = [self.put(folder + "/Cargo.toml", header + dependencies),
                 self.put(folder + "/src/lib.rs", code)]
        checksums = {p.relative_to(self.root / folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in paths}
        self.put(folder + "/.cargo-checksum.json", json.dumps({"package": payload, "files": checksums}))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.put(".cargo/config.toml", '''
            [source.crates-io]
            replace-with = "inventory"
            [source.inventory]
            directory = "shelf"
        ''')
        self.put("Cargo.toml", '''
            [package]
            name = "client"
            version = "1.0.0"
            edition = "2021"
            [dependencies]
            older = { package = "sample-number", version = "1" }
            display = "0.3"
        ''')
        self.put("src/main.rs", 'fn main(){ println!("{} {}",older::number(),display::show()); }')
        self.library("shelf/sample-number-1.0.2", "sample-number", "1.0.2", "1"*64,
                     "#![no_std]\npub fn number() -> i32 { 101 }")
        self.library("shelf/sample-number-2.3.0", "sample-number", "2.3.0", "2"*64,
                     "#![no_std]\npub fn number() -> i32 { 231 }")
        self.library("shelf/display", "display", "0.3.5", "3"*64,
                     "pub fn show() -> i32 { sample_number::number() + 1 }",
                     '[dependencies]\nsample-number = "2.1"\n')
        self.lock = f'''version = 3
            [[package]]
            name = "client"
            version = "1.0.0"
            dependencies = ["sample-number 1.0.2", "display"]
            [[package]]
            name = "display"
            version = "0.3.5"
            source = "{REGISTRY}"
            checksum = "{'3'*64}"
            dependencies = ["sample-number 2.3.0"]
            [[package]]
            name = "sample-number"
            version = "1.0.2"
            source = "{REGISTRY}"
            checksum = "{'1'*64}"
            [[package]]
            name = "sample-number"
            version = "2.3.0"
            source = "{REGISTRY}"
            checksum = "{'2'*64}"
        '''
        self.put("Cargo.lock", self.lock)

    def build(self):
        return check_project(resolve_project(self.root))

    def test_native_and_standalone_consumers(self):
        unit = self.build()
        self.assertEqual(len(unit.crates), 4)
        result = subprocess.run([sys.executable, "-IS", "-"], input=unit.emit_python().encode(),
                                capture_output=True, timeout=20, check=True)
        self.assertEqual(result.stdout.strip(), b"101 232")
        if shutil.which("cargo"):
            reference = subprocess.run(["cargo", "run", "--offline", "--locked", "--quiet"],
                                       cwd=self.root, capture_output=True, timeout=60)
            self.assertEqual(reference.returncode, 0, reference.stderr)
            self.assertEqual(reference.stdout.splitlines(), result.stdout.splitlines())

    def test_no_fallback_to_unlocked_or_incompatible_version(self):
        for old, new in [('["sample-number 2.3.0"]', '["sample-number 1.0.2"]'),
                         (REGISTRY, "registry+https://example.invalid/index"),
                         ("2"*64, "a"*64), ("version = 3", "version = 100")]:
            with self.subTest(value=new), self.assertRaises(CompileError):
                self.put("Cargo.lock", self.lock.replace(old, new))
                self.build()

    def test_modified_file_after_success(self):
        self.build()
        self.put("shelf/display/src/lib.rs", "pub fn show()->i32 { 42 }")
        with self.assertRaisesRegex(CompileError, "checksum"):
            self.build()

    def test_unlisted_module(self):
        self.put("shelf/display/src/unlisted.rs", "")
        with self.assertRaisesRegex(CompileError, "unlisted"):
            self.build()
