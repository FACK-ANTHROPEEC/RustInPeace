"""Cross-feature cases independent of the external source comparison."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from rustinpeace import check_source, CompileError


class PortSemantics(unittest.TestCase):
    def compare(self, source, expected=None):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            if shutil.which("rustc"):
                src = root / "example.rs"
                src.write_text(source, encoding="utf-8")
                exe = root / "native.exe"
                subprocess.run(["rustc", "--edition=2021", "-Awarnings", src, "-o", exe],
                               cwd=root, check=True, timeout=60)
                native = subprocess.run([exe], capture_output=True, check=True, timeout=20)
                output = native.stdout.decode().replace("\r\n", "\n")
                if expected is not None:
                    self.assertEqual(output, expected)
                expected = output
            for release in (False, True):
                program = check_source(source, release=release).emit_python()
                run = subprocess.run([sys.executable, "-IS", "-X", "utf8", "-"],
                                     input=program.encode(), capture_output=True, cwd=root, timeout=20)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertFalse(run.stderr)
                if expected is not None:
                    self.assertEqual(run.stdout.decode().replace("\r\n", "\n"), expected)

    def reject(self, source, code=None):
        with self.assertRaises(CompileError) as error:
            check_source(source)
        if code:
            self.assertEqual(error.exception.code, code)

    def test_interval_partition_product_and_guard(self):
        self.compare(r"""
            const fn band(x: i8) -> i32 {
                match x { ..-8 => 0, -8..0 => 1, 0..=31 => 2, 32.. => 3 }
            }
            const V: i32 = band(-7);
            fn tag(x: u8, b: bool) -> i32 {
                match (x, b) {
                    (0..=20, true) | (0..10, false) => 0,
                    (10..=20, false) => 1,
                    (21.., _) if x == 50 => 2,
                    (21..=255, _) => 3,
                }
            }
            fn main() {
                println!("{} {} {} {} {}", V, tag(20,false), tag(9,true), tag(50,false), band(32));
                for ch in ['a', 'λ', '狐', '🦊'] {
                    println!("{}", matches!(ch, 'a'..='z' | 'α'..='ω',));
                }
            }
        """, "1 1 0 2 3\ntrue\ntrue\nfalse\nfalse\n")
        self.reject("fn f(n:u8)->u8 {match n {..10=>1, 10.. if n>9=>2}} fn main(){}", "E0004")
        self.reject("fn main(){let x=matches!(0, 5..5);}", "E0030")
        self.reject("fn main(){let x=matches!(1u8, ..0);}", "E0579")
        self.reject("const X:bool=match 1 {'a'..='z'=>true,_=>false}; fn main(){}", "E0308")
        self.reject("fn main(){let x=matches!(0u16, b'0'..=b'9');}", "E0308")
        self.reject("fn main(){let x=matches!(8u8, 0..=256);}")

    def test_byte_indexed_string_methods(self):
        self.compare(r"""
            fn size(n: &mut usize) -> usize { *n += 1; 16 }
            fn main() {
                let mut count = 0;
                let mut s = String::with_capacity(size(&mut count));
                s.push_str("é界!");
                println!("{} {:?} {:?}", count, s.split_at(2), s.split_at_checked(3));
                println!("{} {}", s.is_char_boundary(5), s.is_char_boundary(8));
                s.truncate(100);
                s.truncate(5);
                println!("{}", s);
            }
        """, '1 ("é", "界!") None\ntrue false\né界\n')
        self.reject('fn main(){let s=String::new(); s.truncate(0);}', "E0596")
        self.reject('fn main(){let mut s=String::from("abc"); let p=s.split_at(1);'
                    's.truncate(0); println!("{:?}",p);}')
        self.reject('fn main(){let _=String::with_capacity(4i32);}', "E0308")

    def test_separator_boundaries(self):
        self.compare(r"""
            fn main(){
                for s in ["", "é", "aba", "aaaaa", "baaa", "aaab"] {
                    for sep in ["", "a", "aa", "ba"] {
                        println!("{:?} {:?} {:?} {:?} {:?}",
                            s.split(sep).collect::<Vec<_>>(),
                            s.rsplit(sep).collect::<Vec<_>>(),
                            s.split_terminator(sep).collect::<Vec<_>>(),
                            s.rsplit_terminator(sep).collect::<Vec<_>>(),
                            s.split_inclusive(sep).collect::<Vec<_>>());
                    }
                }
            }
        """)

    def test_bytes_and_arrays(self):
        self.compare(r"""
            fn main(){
                let data = [1u8,2,3,4,251];
                let (groups, tail) = data.as_chunks::<2>();
                let (lead, back) = data.as_rchunks::<2>();
                println!("{:?} {:?} {:?} {:?}", groups, tail, lead, back);
                for &v in &data {
                    println!("{} {} {} {} {}", v.div_ceil(2), v.is_multiple_of(0),
                             v.is_ascii(), (2..=4).contains(&v), (..4).contains(&v));
                }
                println!("{} {}", i8::MIN.unsigned_abs(), 0u16.is_multiple_of(0));
            }
        """)
        self.reject("fn main(){let _ = [1,2].as_chunks::<u8>();}")
        self.reject("fn main(){let _ = (0..3).contains(2);}", "E0308")
        self.reject("fn main(){let _ = 5u8.div_ceil(2u32);}", "E0308")

    def test_borrow_of_a_view_and_borrow_of_its_slot(self):
        self.compare(r"""
            struct Cursor<'a>(&'a str);
            impl<'a> Cursor<'a> {
                fn take(&mut self, n:usize) -> &'a str {
                    let saved = &self.0[..n];
                    self.0 = &self.0[n..];
                    saved
                }
            }
            fn main() {
                let mut data = Cursor("abc");
                let a = data.take(1);
                let b = data.take(2);
                println!("{} {}", a,b);
            }
        """, "a bc\n")
        self.reject('fn main(){let mut p=("abc",); let r=&p.0; p.0=""; println!("{}",r);}', "E0506")
        self.reject('fn main(){let mut p=(String::from("abc"),); let r=&p.0[..]; '
                    'p.0=String::new(); println!("{}",r);}', "E0506")

    def test_generic_item_equations_and_iterator_return(self):
        self.compare(r"""
            fn total<I: Iterator<Item=u16>>(it:I)->u16 { it.sum() }
            fn double<I,T>(it:I) -> Vec<T> where I: IntoIterator<Item=T> {
                it.into_iter().collect()
            }
            fn letters() -> impl Iterator<Item=char> { "hé".chars() }
            fn nums() -> impl Iterator<Item=u16> { (0u16..4).map(|x| x*3) }
            fn main(){
                assert_eq!(letters().count(), 2);
                println!("{} {:?}", total(nums()), double([3u8,4]));
            }
        """, "18 [3, 4]\n")
        self.reject("fn f<I: Iterator<Item=u8>>(i:I){} fn main(){ f(vec![1u8]); }", "E0277")
        self.reject("fn f<I: IntoIterator<Item=u8>>(i:I){} fn main(){ f([1i8]); }")
        self.reject("fn f()->impl Iterator<Item=u8>{0i32..3} fn main(){}")

    def test_cow_and_mutable_closure_binding(self):
        self.compare(r"""
            use std::borrow::Cow;
            fn label(s:&str)->Cow<'_,str> {
                match s { "" => String::from("unknown").into(), _ => s.into() }
            }
            fn names<I,S>(words:I)->String where I: IntoIterator<Item=S>, S: AsRef<str> {
                words.into_iter().fold(String::new(), |mut buf, word| {
                    buf.push_str(word.as_ref());
                    buf
                })
            }
            fn main(){
                println!("{} {} {}", names(["a","b"]), label("é").len(), label("").into_owned());
            }
        """, "ab 2 unknown\n")
        self.reject('fn f<I: IntoIterator<Item=String>>(a:I){} fn main(){f(["x"]);}')
        self.reject('fn main(){ let _ = [1].into_iter().fold(0, |a,x|{a+=x;a}); }')
        self.reject('struct S; impl std::error::Error for S {} fn main(){}', "E0277")

    def test_static_rows_and_unsafe_expression(self):
        self.compare(r"""
            #[rustfmt::skip]
            static ROWS: &[(&str,Option<&[&str]>)] = &[("up",Some(&["north"])),("down",None)];
            fn main(){
                let mut i;
                i = 0;
                while i < ROWS.len() {
                    println!("{:?}", ROWS[i]);
                    i += 1;
                }
                let n = unsafe {String::from_utf8_unchecked(vec![65u8,66])}.len();
                println!("{}", n);
            }
        """, '("up", Some(["north"]))\n("down", None)\n2\n')
        self.reject('fn main(){core::hint::unreachable_unchecked();}', "E0133")
        self.reject('fn main(){let _=String::from_utf8_unchecked(vec![65u8]);}', "E0133")
        self.reject('const X: &[u8] = &[4i32]; fn main(){}', "E0308")
