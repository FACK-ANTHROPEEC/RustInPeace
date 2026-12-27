"""Parameterized trait contracts across declaration, lookup and code generation."""
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from rustinpeace import CompileError, compile_source


CONTRACT = """
    pub trait Apply<Input> {
        type Output: Copy;
        fn apply(&self, input: Input) -> Self::Output;
    }
    pub trait Service<T>: Apply<T> {}
    pub struct Cache<T>(pub T);
    impl<V> Apply<(V, bool)> for Cache<V> where V: Copy {
        type Output = V;
        fn apply(&self, pair: (V, bool)) -> V {
            if pair.1 { pair.0 } else { self.0 }
        }
    }
    impl<T: Copy> Service<(T, bool)> for Cache<T> {}
"""

VALID = [
    (CONTRACT + """
        fn invoke<U, S>(s: S, x: U) -> S::Output where S: Service<(U, bool)> {
            s.apply((x, false))
        }
        fn main() {
            let c = Cache(7u8);
            println!("{} {}", c.apply((4u8, true)), invoke(c, 9u8));
        }""", "4 7"),
    ("""
        mod contract {
            pub trait Pair<A> {
                fn pair<B>(&self, a: A, b: B) -> (A, B) where B: Copy;
                fn pass(&self, v: A) -> A { v }
            }
            pub struct Counter<T>(pub T) where T: Copy;
            impl<X> Pair<X> for Counter<X> where X: Copy {
                fn pair<C: Copy>(&self, _: X, b: C) -> (X, C) { (self.0, b) }
            }
        }
        use contract::{Counter, Pair};
        type Width = u16;
        fn run<C: Pair<Width>>(c: C) -> (u16, bool) { c.pair(3, false) }
        fn main() {
            let c = Counter(42u16);
            println!("{:?} {} {:?}", c.pair::<i8>(3, 1), c.pass(6), run(c));
        }""", "(42, 1) 6 (42, false)"),
    ("""
        impl<X: Copy> Echo<X> for Tag {
            fn echo(&self, x: X) -> X { x }
        }
        struct Tag;
        trait Echo<A> where A: Copy { fn echo(&self, x: A) -> A; }
        fn main() {
            let t = Tag;
            println!("{} {}", t.echo(true), t.echo(8i16));
        }""", "true 8"),
    ("""
        trait Size<T> {
            #[cfg(any())] type Ignored;
            #[cfg(any())] fn missing(&self) -> Undefined;
            fn size(&self, #[cfg(any())] phantom: Undefined, x: T) -> i32;
        }
        struct Table<T> where T: Copy { value: T }
        impl<T: Copy> Size<T> for Table<T> {
            #[cfg(any())] type Ignored = Unknown;
            fn size(&self, _: T) -> i32 { 6 }
        }
        impl<T> Table<T> where T: Copy {
            fn value(&self) -> T { self.value }
        }
        fn main() {
            let table = Table { value: 1 };
            println!("{} {}", table.size(2), table.value());
        }""", "6 1"),
]

INVALID = [
    ("struct Row<T>(T) where T: Copy; fn f(x: Row<String>) {}", "E0277"),
    ("struct Row<T: Copy>(T); impl<T> Row<T> { fn get(&self){} }", "E0277"),
    ("trait Read {} struct Row<T: Copy>(T); impl<X> Read for Row<X> {}", "E0277"),
    ("trait Read<T: Copy> {} fn f<R: Read<String>>() {}", "E0277"),
    ("trait Link<T> {} struct A; impl Link for A {}", "E0107"),
    ("trait Link {} struct A; impl Link<bool> for A {}", "E0107"),
    ("trait Link<T> {} fn f<S: Link>() {}", "E0107"),
    ("trait Link<T> {} struct A; impl<X> Link<i32> for A {}", "E0207"),
    ("trait Link<T: Copy> {} struct A; impl Link<String> for A {}", "E0277"),
    ("trait Link<T> { type Data: Copy; } struct A; impl Link<i32> for A { type Data = String; }", "E0277"),
    ("trait Link<T> { fn get(&self,t:T); } struct A; impl Link<i32> for A { fn get(&self,t:bool){} }", "E0053"),
    ("trait Link { fn get<T>(&self,t:T); } struct A; impl Link for A { fn get(&self,t:i32){} }", "E0049"),
    ("trait Link { fn get<T>(&self,t:T); } struct A; impl Link for A { fn get<U:Copy>(&self,t:U){} }", "E0276"),
    ("trait Link { fn get<T>(&self,t:T); } fn check(_: &dyn Link){}", "E0038"),
    ("trait Link<T>: Link<Vec<T>> {}", "E0391"),
    (CONTRACT + "fn req<S: Apply<(u8, bool)>>(s:S){} fn test(){req(Cache(2u16));}", "E0277"),
    (CONTRACT.replace("Service<(T, bool)>", "Service<(T, i32)>"), "E0277"),
]


class ParameterizedTraits(unittest.TestCase):
    def test_dispatch(self):
        for source, expected in VALID:
            for release in (False, True):
                with self.subTest(source=source, release=release):
                    script = compile_source(source, release=release)
                    cp = subprocess.run([sys.executable, "-I", "-S", "-"], input=script.encode(),
                                        capture_output=True, timeout=12)
                    self.assertEqual((cp.returncode, cp.stderr), (0, b""))
                    self.assertEqual(cp.stdout.decode().strip(), expected)

    def test_contract_errors(self):
        for source, code in INVALID:
            with self.subTest(source=source):
                with self.assertRaises(CompileError) as caught:
                    compile_source(source + "\nfn main() {}")
                self.assertEqual(caught.exception.code, code)

    @unittest.skipUnless(shutil.which("rustc"), "requires rustc")
    def test_native_contracts(self):
        with tempfile.TemporaryDirectory() as folder:
            for i, (source, expected) in enumerate(VALID):
                with self.subTest(i=i):
                    exe = Path(folder) / f"native{i}.exe"
                    subprocess.run(["rustc", "--edition=2021", "-Awarnings", "-o", exe, "-"],
                                   input=source, cwd=folder, text=True, check=True, timeout=45)
                    native = subprocess.run([exe], capture_output=True, text=True, check=True, timeout=12)
                    self.assertEqual(native.stdout.strip(), expected)
            for i, (source, code) in enumerate(INVALID):
                with self.subTest(i=i):
                    cp = subprocess.run(["rustc", "--edition=2021", "--crate-type=lib", "--emit=metadata",
                                         "--error-format=short", "-Awarnings", "-"],
                                        input=source, text=True, cwd=folder, capture_output=True, timeout=30)
                    self.assertNotEqual(cp.returncode, 0)
                    self.assertIn(code, cp.stderr)
