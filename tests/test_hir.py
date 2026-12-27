"""Unit tests for the typed HIR snapshot (`rustinpeace.hir`)."""

import dataclasses
import unittest
from pathlib import Path

from rustinpeace.checker import Checker
from rustinpeace.hir import HirProgram, lower_to_hir, validate_hir
from rustinpeace.lexer import lex
from rustinpeace.macro_expand import preprocess_macros
from rustinpeace.parser import Parser

ROOT = Path(__file__).resolve().parent.parent


def _check_source(src: str) -> Checker:
    src = preprocess_macros(src)
    prog = Parser(lex(src)).parse_program()
    checker = Checker(prog)
    checker.check()
    return checker


class TestHirLowering(unittest.TestCase):
    def test_lower_and_validate_copy_consts_and_glob_variants(self):
        src = """
        const LIMIT: i64 = 42;

        #[derive(Copy, Clone)]
        struct Point { x: i64, y: i64 }

        enum Shape {
            Circle(i64),
            Point(Point),
        }

        use Shape::*;

        fn main() {
            let p = Point { x: 1, y: LIMIT };
            let _s = Point(p);
            let _c = Circle(5);
        }
        """
        checker = _check_source(src)
        self.assertEqual(checker.errors, [])
        hir = lower_to_hir(checker)
        self.assertIsInstance(hir, HirProgram)
        self.assertTrue(dataclasses.is_dataclass(hir))
        with self.assertRaises(dataclasses.FrozenInstanceError):
            hir.consts = {}  # type: ignore[misc]

        self.assertEqual(validate_hir(hir), [])
        self.assertIn("Point", hir.copy_types)
        self.assertIn("LIMIT", hir.consts)
        self.assertEqual(hir.glob_variants.get("Circle"), ("Shape", "Circle"))
        self.assertEqual(hir.glob_variants.get("Point"), ("Shape", "Point"))
        self.assertGreater(len(hir.node_types), 0)
        self.assertGreater(len(hir.call_kinds), 0)

    def test_lower_real_candidates(self):
        for rel in ("target/candidates/flatten-a-list.rs", "target/candidates/letter-frequency.rs"):
            path = ROOT / rel
            if not path.exists():
                continue
            with self.subTest(candidate=rel):
                src = path.read_text(encoding="utf-8")
                checker = _check_source(src)
                self.assertEqual(checker.errors, [])
                hir = lower_to_hir(checker)
                self.assertEqual(validate_hir(hir), [])
                self.assertIn("main", hir.fns)
                self.assertGreater(len(hir.node_types), 0)
                self.assertIn("main", hir.cfgs)
                for fn_name, fn_cfg in hir.cfgs.items():
                    self.assertIn(fn_cfg.entry, fn_cfg.blocks, f"bad entry block for {fn_name}")
                self.assertIsNotNone(hir.trait_resolver)
                self.assertEqual(hir.trait_resolver.check_bounds("i32", ["Copy", "Eq", "Hash"]), [])
                self.assertEqual(hir.trait_resolver.check_bounds("f64", ["Eq", "Ord", "Hash"]), ["Eq", "Ord", "Hash"])

    def test_checker_build_trait_resolver_and_hir_cfgs(self):
        src = """
        trait Double { fn dbl(&self) -> i64; }
        struct Num { v: i64 }
        impl Double for Num {
            fn dbl(&self) -> i64 { self.v * 2 }
        }
        fn helper(x: i64) -> i64 { x + 1 }
        fn main() {
            let n = Num { v: helper(20) };
            let _ = n.dbl();
        }
        """
        checker = _check_source(src)
        self.assertEqual(checker.errors, [])
        tr = checker.build_trait_resolver()
        resolved = tr.resolve_method("Num", "dbl")
        self.assertEqual(resolved.trait_name, "Double")
        self.assertEqual(resolved.ret_type, "i64")
        hir = checker.build_hir()
        self.assertEqual(set(hir.cfgs), {"helper", "main", "<Num as Double>::dbl"})
        self.assertIsNotNone(hir.trait_resolver.resolve_method("Num", "dbl"))

    def test_validate_hir_catches_invariants(self):
        bad = HirProgram(
            program=None,
            fns={},
            structs={},
            tuple_structs={},
            enums={"Color": {"Red": None}},
            traits={},
            trait_impls={},
            copy_types=frozenset({"Ghost"}),
            consts={"": 1},
            glob_variants={
                "MissingEnum": ("NoSuchEnum", "A"),
                "MissingVar": ("Color", "Blue"),
            },
            iter_items={},
            node_types={},
            call_kinds={},
        )
        errs = validate_hir(bad)
        self.assertTrue(any("MissingEnum" in e for e in errs))
        self.assertTrue(any("MissingVar" in e for e in errs))
        self.assertTrue(any("Ghost" in e for e in errs))
        self.assertTrue(any("invalid const key" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
