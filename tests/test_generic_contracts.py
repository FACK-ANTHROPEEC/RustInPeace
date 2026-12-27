"""Generic contracts must be checked at declarations, calls and crate boundaries."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import CompileError, check_project, check_source
from rustinpeace.project import resolve_project


READ = """
trait Source { type Data; fn read(&self) -> Self::Data; }
struct Holder<X>(X);
impl<T: Copy> Source for Holder<T> {
    type Data = T;
    fn read(&self) -> T { self.0 }
}
"""


class GenericContracts(unittest.TestCase):
    def reject(self, text, code):
        with self.assertRaises(CompileError) as error:
            check_source(text, require_main=False)
        self.assertEqual(error.exception.code, code)

    def compare(self, text, expected):
        if shutil.which("rustc"):
            with tempfile.TemporaryDirectory() as temp:
                src = Path(temp) / "client.rs"
                src.write_text(text, encoding="utf-8")
                exe = src.with_suffix(".exe")
                subprocess.run(["rustc", "--edition=2021", "-Awarnings", src, "-o", exe],
                               cwd=temp, timeout=60, check=True)
                self.assertEqual(subprocess.check_output([exe], timeout=15).decode().splitlines(), expected)
        for release in (False, True):
            script = check_source(text, release=release).emit_python()
            proc = subprocess.run([sys.executable, "-IS", "-X", "utf8", "-"], input=script.encode(),
                                  capture_output=True, timeout=15)
            self.assertEqual((proc.returncode, proc.stderr), (0, b""))
            self.assertEqual(proc.stdout.decode().splitlines(), expected)

    def test_associated_equations_and_forwarding(self):
        self.compare(READ + """
            fn get<S: Source<Data = D>, D>(x: S) -> D { x.read() }
            fn forward<A>(a: A) -> u16 where A: Source<Data = u16> { get(a) }
            fn copy<S: Source>(x: S) -> S::Data where S::Data: Copy { x.read() }
            fn main() {
                let n = get(Holder(7u8));
                println!("{} {} {:?}", n, forward(Holder(8u16)), copy(Holder((3,true))));
            }
        """, ["7 8 (3, true)"])
        use = READ + "fn take<S:Source<Data=u8>>(_: S) {} "
        self.reject(use + "fn bad(){ take(Holder(7u16)); }", "E0271")
        self.reject(use + "fn bad<T:Source>(a:T){ take(a); }", "E0271")
        self.reject(READ + "fn bad<X:Source<Other=u8>>(_:X){}", "E0220")
        self.reject(READ + "fn bad<X:Source<Data=u8,Data=u8>>(_:X){}", "E0719")

    def test_reference_and_projection_predicates(self):
        api = """
            fn collect<I: IntoIterator>(i: I) -> Vec<I::Item> where I::Item: Copy {
                i.into_iter().collect()
            }
            fn first<'a, C, E>(c: &'a C) -> Option<E>
                where &'a C: IntoIterator<Item = E> { c.into_iter().next() }
        """
        self.compare(api + """
            fn main() {
                let xs = vec![8u16, 10];
                println!("{:?} {:?}", first(&xs), collect([1,2,3]));
            }
        """, ["Some(8) [1, 2, 3]"])
        self.reject(api + "fn bad(){collect([String::new()]);}", "E0277")
        self.reject(api + """fn bad(){
            let mut x=[1,2]; let y=first(&x); x[0]=9; println!("{:?}", y);
        }""", "E0502")
        self.reject("fn bad<I: IntoIterator>(_:I) where I::Missing: Copy {}", "E0220")

    def test_outlives_preserves_reference_depth(self):
        keep = "fn keep<'a,T:'a>(_:T) where 'a:'static {} "
        self.reject(keep + "fn bad(){let n=1;keep(&n);}", "E0597")
        self.reject(keep + "fn bad(){let n=1;keep(Some(&n));}", "E0597")
        self.reject(keep + "fn bad<T>(item:T){keep(item);}", "E0310")
        self.reject(keep + "fn bad(n:&i32){keep(n);}", "E0521")
        self.reject("fn bad<T:'missing>(_:T){}", "E0261")
        self.reject("struct Broken<'a,T:'bad>(&'a T);", "E0261")
        for decl, init in (("struct Pin<T:'static>(T);", "Pin(&x)"),
                           ("struct Pin<T:'static>{v:T}", "Pin{v:&x}"),
                           ("enum Pin<T:'static>{Hold(T)}", "Pin::Hold(&x)")):
            self.reject(decl + "fn bad(){let x=3;let _=" + init + ";}", "E0597")
        check_source(keep + """
            fn forward<'a,T>(v:T) where T:'a, 'a:'static { keep(v); }
            fn view<T:'static>(_: &T){}
            fn call<T>(v:&'static T){ keep(v); }
            fn main(){let n=1; view(&n); forward(String::new());}
        """)

    def test_anonymous_type_slots_and_slice_views(self):
        self.compare("""
            fn lens(a:impl AsRef<str>, b:impl AsRef<str>)->usize {
                a.as_ref().len() + b.as_ref().len()
            }
            fn view<'a,S: ?Sized + AsRef<[T]>,T>(s:&'a S)->&'a [T] {s.as_ref()}
            fn main() {
                let v=vec![11u16,12];
                println!("{} {:?} {:?}",lens("é",String::from("abc")),view(&v),view("hé"));
            }
        """, ["5 [11, 12] [104, 195, 169]"])
        self.reject("fn f(x:impl AsRef<str>){} fn bad(){ f(1u32); }", "E0277")
        self.reject("fn f(x:impl Copy){} fn bad(){ f::<i32>(3); }", "E0107")
        self.reject("fn bad<T:?Sized>(_:T){}", "E0277")
        self.reject("fn f<T:AsRef<[u8]>>(_:T){} fn bad(){f([1i16]);}", "E0277")

    def test_conditional_marker_and_generic_from(self):
        api = """
            trait Key: Copy + Eq {}
            impl<A: Copy + Eq> Key for A {}
            struct Storage<T>(T);
            impl<U: Key> From<U> for Storage<U> { fn from(x:U)->Self { Self(x) } }
            impl<V: Key> Storage<V> { fn value(&self)->V { self.0 } }
        """
        self.compare(api + """
            fn convert<I:Into<Option<u16>>>(i:I)->Option<u16> { i.into() }
            fn main(){
                let s=Storage::from(19u32);
                println!("{} {:?} {:?} {:?}",s.value(),convert(3),convert(Some(2)),convert(None));
            }
        """, ["19 Some(3) Some(2) None"])
        self.reject(api + "fn bad(){ Storage::from(String::new()); }", "E0277")
        self.reject(api + "impl<X:Key> Key for X {}", "E0119")

    def test_constructor_inferred_from_method(self):
        api = """
            struct List<T>(Vec<T>);
            impl<U> List<U> {
                fn new()->Self{ Self(Vec::new()) }
                fn put(&mut self, v:U){ self.0.push(v); }
            }
        """
        self.compare(api + """
            fn main(){ let mut l=List::new(); l.put(5u16); println!("{:?}",l.0); }
        """, ["[5]"])
        self.reject(api + "fn bad(){let mut l=List::new(); l.put(true);l.put(10);}", "E0308")

    def test_nested_item_projection_and_debug_marks(self):
        self.compare(r"""
            fn gather<I: IntoIterator<Item=char>>(i:I)->Vec<I::Item>{
                i.into_iter().collect()
            }
            fn main(){
                println!("{:?} {:?}", gather("x\u{20dd}".chars()), "a\u{0308}");
            }
        """, [r"""['x', '\u{20dd}'] "a\u{308}" """.rstrip()])


class RootPatches(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.manifest = """
            [workspace]
            members = ["consumer", "layer"]
            resolver = "2"
            [patch.crates-io]
            patched = { package="measure", path="../local" }
        """
        self.put("workspace/Cargo.toml", self.manifest)
        self.put("local/Cargo.toml", '[package]\nname="measure"\nversion="2.1.0"\nedition="2021"')
        self.put("local/src/lib.rs", """
            pub trait Value { type Unit; fn get(&self)->Self::Unit; }
            pub struct Count(pub u16);
            impl Value for Count { type Unit=u16; fn get(&self)->u16 { self.0 } }
        """)
        self.put("workspace/layer/Cargo.toml", """
            [package]
            name="layer"
            version="0.1.0"
            edition="2021"
            [dependencies]
            reading={package="measure", version="2"}
        """)
        self.put("workspace/layer/src/lib.rs", """
            pub fn get<'a,S:'a,T>(x:&'a S)->T where S:reading::Value<Unit=T>{x.get()}
        """)
        self.put("workspace/consumer/Cargo.toml", """
            [package]
            name="consumer"
            version="0.1.0"
            edition="2021"
            [dependencies]
            layer={path="../layer"}
            units={package="measure",version="~2.1"}
        """)
        self.put("workspace/consumer/src/main.rs",
                 'fn main(){ println!("{}", layer::get(&units::Count(41))); }')
        self.client = self.root / "workspace/consumer"

    def put(self, rel, text):
        p = self.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")

    def test_shared_type_identity_and_locked_graph(self):
        def run():
            unit = check_project(resolve_project(self.client))
            self.assertEqual(len(unit.crates), 3)
            return subprocess.check_output([sys.executable, "-IS", "-"],
                                           input=unit.emit_python().encode(), timeout=15).splitlines()
        self.assertEqual(run(), [b"41"])
        if shutil.which("cargo") and sys.version_info >= (3, 11):
            output = subprocess.check_output(["cargo", "run", "--quiet", "--offline"],
                                             cwd=self.client, timeout=60)
            self.assertEqual(run(), output.splitlines())
            lock = self.client.parent / "Cargo.lock"
            lock.write_text(lock.read_text().replace('version = "2.1.0"', 'version = "2.2.0"'))
            with self.assertRaisesRegex(CompileError, "locked version"):
                run()

    def test_patch_cannot_override_version_or_type_constraints(self):
        self.put("local/Cargo.toml", '[package]\nname="measure"\nversion="1.0.0"')
        with self.assertRaises(CompileError):
            check_project(resolve_project(self.client))
        self.put("local/Cargo.toml", '[package]\nname="measure"\nversion="2.1.0"')
        self.put("workspace/consumer/src/main.rs",
                 "fn main(){let _:bool=layer::get(&units::Count(1));}")
        with self.assertRaises(CompileError) as error:
            check_project(resolve_project(self.client))
        self.assertEqual(error.exception.code, "E0271")
