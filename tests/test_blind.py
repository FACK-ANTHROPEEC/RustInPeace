"""Exercise the evaluation protocol with synthetic documents and compilers only."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
from urllib.parse import urlencode
import zipfile

from tools import blind, cached_crates


def page(path, sources):
    path.parent.mkdir(parents=True, exist_ok=True)
    links = []
    for src in sources:
        query = urlencode({"code": "#![allow(unused)]\n" + src, "edition": "2021"})
        links.append('<a href="https://play.rust-lang.org/?' + query.replace("&", "&amp;") + '">run</a>')
    path.write_text("".join(links), encoding="utf-8")


def program(i):
    return f"fn main() {{ assert_eq!({i}, {i}); }}"


def bundle(path, expression):
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("rustinpeace/__init__.py", """
class CompileError(Exception):
    title = 'not supported'
    code = None
def compile_source(src):
    """ + expression + "\n")
    return path


class BlindTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.std = self.root / "std"
        self.out = self.root / "round"

    def test_exclusions_and_balanced_deterministic_sampling(self):
        page(self.std / "primitive.str.html", [
            program(1), program(1) + " // same input", program(2), program(3),
            "fn main() {}", "fn main() { assert!(std::fs::read(\"secret\").is_ok()); }",
            "fn main() { assert!(true); unsafe {} }",
        ])
        page(self.std / "iter/trait.Example.html", [program(4)])
        page(self.std / "net/index.html", [program(5)])
        pool = list(blind.candidates(self.std))
        self.assertEqual(len(pool), 5)
        excluded = {blind.fingerprint(program(2).replace(" ", ""))}
        batch = blind.select(pool, excluded, 3)
        self.assertEqual(batch, blind.select(pool, excluded, 3))
        self.assertEqual([case["group"] for case, _ in batch], ["iteration", "text", "text"])
        self.assertEqual({case["edition"] for case, _ in batch}, {"2021"})
        self.assertEqual({src.split(" //")[0] for _, src in batch},
                         {program(1), program(3), program(4)})
        with self.assertRaises(ValueError):
            blind.select(pool, excluded, 4)

    def test_freeze_and_tamper_detection(self):
        page(self.std / "primitive.str.html", [program(7), program(8)])
        base = bundle(self.root / "old.pyz", "raise CompileError()")
        new = bundle(self.root / "new.pyz", "return 'print(123)'")
        with mock.patch.object(blind, "toolchain", return_value=("rustc", "mock", self.root)), \
                mock.patch.object(blind, "SAMPLE_SIZE", 2), \
                mock.patch.object(blind, "exclusions", return_value=set()), \
                mock.patch.object(blind, "compile_batch") as compile_batch, \
                contextlib.redirect_stdout(io.StringIO()):
            blind.prepare(self.out, base, new)
            compile_batch.assert_not_called()
            blind.verify(self.out)
            for name in ["inputs/0000.rs", "baseline.pyz", "candidate.pyz", "manifest.json"]:
                with self.subTest(name=name):
                    path = self.out / name
                    original = path.read_bytes()
                    path.write_bytes(original + b" ")
                    with self.assertRaises(ValueError):
                        blind.verify(self.out)
                    path.write_bytes(original)
            page(self.std / "primitive.str.html", [program(7), program(9)])
            with self.assertRaises(ValueError):
                blind.verify(self.out)

    def test_run_uses_both_archives_preserves_invalid_refs_and_reports_gains(self):
        page(self.std / "iter/index.html", [program(1), program(2)])
        base = bundle(self.root / "old.pyz", "raise CompileError()")
        new = bundle(self.root / "new.pyz", "return 'print(123)'")
        oracle = dict(exit=0, stdout="123\n", stderr="")
        refs = [dict(status="valid", result=oracle), dict(status="compile_error")]
        with mock.patch.object(blind, "toolchain", return_value=("rustc", "mock", self.root)), \
                mock.patch.object(blind, "SAMPLE_SIZE", 2), \
                mock.patch.object(blind, "exclusions", return_value=set()), \
                mock.patch.object(blind, "reference", side_effect=refs), \
                contextlib.redirect_stdout(io.StringIO()):
            blind.prepare(self.out, base, new)
            self.assertEqual(blind.run(self.out, 1), 1)  # too few valid references
            with self.assertRaises(FileExistsError):
                blind.run(self.out, 1)
        report = json.loads((self.out / "report.json").read_bytes())
        self.assertEqual((report["total"], report["valid"], report["gains"]), (2, 1, [0]))
        self.assertEqual(report["results"], {"baseline": {"compile_error": 1}, "candidate": {"pass": 1}})
        self.assertEqual(report["rustc"], {"valid": 1, "compile_error": 1})
        data = (self.out / "results.jsonl").read_bytes()
        self.assertEqual(report["results_sha256"], blind.digest(data))
        self.assertEqual(json.loads(data.splitlines()[1])["candidate"]["status"], "unscored")

    def test_distinguish_execution_errors_from_wrong_answers(self):
        oracle = dict(exit=0, stdout="abc", stderr="")
        for outcome, status in [
            (dict(oracle, stdout=""), "output_mismatch"),
            (dict(oracle, stderr="warning"), "output_mismatch"),
            (dict(oracle, exit=1), "runtime_error"),
            (dict(timeout=True), "runtime_timeout"),
            (oracle, "pass"),
        ]:
            with self.subTest(status=status), mock.patch.object(blind, "execute", return_value=outcome):
                self.assertEqual(blind.compare({"script": ""}, oracle)["status"], status)
        bad = bundle(self.root / "bad.pyz", "raise RuntimeError('bug')")
        crash, = blind.compile_batch(bad, [program(42)])
        self.assertEqual(crash["status"], "internal_error")
        row = dict(id=5, group="text", rustc={"status": "valid"}, baseline={"status": "pass"},
                   candidate=crash)
        self.assertEqual(blind.summary([row])["regressions"], [5])


@unittest.skipUnless(sys.version_info >= (3, 11), "the optional crates survey requires tomllib")
class PackageSurveyTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.cache = self.root / "cache" / cached_crates.REGISTRY
        self.index = self.root / "index" / cached_crates.REGISTRY / ".cache"
        self.cache.mkdir(parents=True)
        self.index.mkdir(parents=True)

    def package(self, name, extra="", **files):
        path = self.cache / f"{name}-1.2.0.crate"
        manifest = f'[package]\nname="{name}"\nversion="1.2.0"\nlicense="MIT"\n' + extra
        data = {"Cargo.toml": manifest, "src/lib.rs": "pub fn api() {}", **files}
        with tarfile.open(path, "w:gz") as archive:
            for key, src in data.items():
                info = tarfile.TarInfo(path.stem + "/" + key)
                info.size = len(src.encode())
                archive.addfile(info, io.BytesIO(src.encode()))
        record = dict(name=name, vers="1.2.0", cksum=blind.digest(path.read_bytes()))
        (self.index / name).write_bytes(b"index\x001.2.0\x00" + json.dumps(record).encode() + b"\0")
        return path

    def test_verified_dependencies_and_project_exclusions(self):
        source = self.package("real", **{"src/extra.rs": "fn extra() {}"})
        self.package("proc", "[lib]\nproc-macro=true")
        self.package("build-script", **{"build.rs": "fn main() {}"})
        self.package("required", '[dependencies]\nother="1"')
        self.package("seen")
        with mock.patch.object(cached_crates, "MIN_LIBRARIES", 1):
            only, = cached_crates.select(self.root, {"seen"})
        self.assertEqual((only["name"], only["group"]), ("real", "multiple"))
        dest = self.root / "extracted"
        cached_crates.extract(self.root, only, dest)
        self.assertEqual((dest / "src/extra.rs").read_bytes(), b"fn extra() {}")
        source.write_bytes(b"changed")
        with self.assertRaises(ValueError):
            cached_crates.extract(self.root, only, dest)

    def test_archive_rejects_links_and_traversal(self):
        for name in ["pkg/../bad", "pkg/C:/bad", "other/pkg.rs", "pkg/..\\bad", "/root/secret"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                cached_crates.relative(tarfile.TarInfo(name), "pkg")
        link = tarfile.TarInfo("pkg/src/lib.rs")
        link.type = tarfile.SYMTYPE
        with self.assertRaises(ValueError):
            cached_crates.relative(link, "pkg")

    def test_incompatible_filenames_remain_unscored(self):
        self.package("casefold")
        with mock.patch.object(cached_crates, "MIN_LIBRARIES", 1):
            selected, = cached_crates.select(self.root, set())
        conflict = FileExistsError(17, "file exists", "Readme.md")
        ref, build = mock.Mock(), mock.Mock()
        with mock.patch.object(cached_crates, "extract", side_effect=conflict):
            row, = cached_crates.measure(self.root, "rustc", [(7, (selected, None))],
                                         ref, build, blind.VERSIONS)
        self.assertEqual(row["id"], 7)
        self.assertEqual(row["rustc"]["status"], "extraction_collision")
        self.assertTrue(all(row[key]["status"] == "unscored" for key in blind.VERSIONS))
        ref.assert_not_called()
        build.assert_not_called()

    def test_never_execute_generated_library_code(self):
        self.package("safe")
        with mock.patch.object(cached_crates, "MIN_LIBRARIES", 1):
            selected, = cached_crates.select(self.root, set())
        reference = mock.Mock(return_value={"exit": 0, "stdout": "", "stderr": ""})
        compile_batch = mock.Mock(return_value=[{"status": "pass", "script_bytes": 10}])
        with mock.patch.object(cached_crates, "registry", return_value=self.root):
            row, = cached_crates.measure(self.root, "rustc", [(0, (selected, None))],
                                         reference, compile_batch, blind.VERSIONS)
        self.assertEqual(row["candidate"]["status"], "pass")
        self.assertEqual(compile_batch.call_count, 2)
        reference.assert_called_once()
        self.assertIn("--emit=metadata", reference.call_args.args[0])
