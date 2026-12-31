"""Associated types must survive changes in how a generic callable is used."""
import subprocess
import sys
import unittest

from rustinpeace import CompileError, check_source


API = """
trait Read { type Value; fn read(self)->Self::Value; }
struct Packet<X>(X);
impl<Elem> Read for Packet<Elem> {
    type Value=Elem;
    fn read(self)->Elem{ self.0 }
}
fn unpack<P:Read>(p:P)-><P as Read>::Value { p.read() }
"""


class AssociatedCalls(unittest.TestCase):
    def reject(self, program, code):
        with self.assertRaises(CompileError) as exc:
            check_source(API + program)
        self.assertIn(code, [x.code for x in getattr(exc.exception, "errors", [exc.exception])])

    def execute(self, program, expected):
        for release in (False, True):
            unit = check_source(API + program, release=release)
            run = subprocess.run([sys.executable, "-IS", "-"], input=unit.emit_python().encode(),
                                 capture_output=True, timeout=15)
            self.assertEqual((run.returncode, run.stderr), (0, b""))
            self.assertEqual(run.stdout.decode().splitlines(), expected)

    def test_function_values_are_independent_across_bindings(self):
        body = check_source(API + """
            fn main(){
                let bytes = unpack;
                let bits = unpack;
                let v = bytes(Packet(None));
                let w = bits(Packet(false));
                let typed: Option<u8> = v;
            }
        """).hir.fns["main"].body
        a, b, v, w, _ = body.stmts
        self.assertEqual(a.inferred_ty, "fn(Packet<Option<u8>>)->Option<u8>")
        self.assertEqual(b.inferred_ty, "fn(Packet<bool>)->bool")
        self.assertEqual((v.inferred_ty, w.inferred_ty), ("Option<u8>", "bool"))
        self.reject("fn main(){ let f = unpack; f(Packet(3u8)); f(Packet(true)); }", "E0308")
        self.reject("fn main(){ let f: fn(Packet<bool>)->u16 = unpack; }", "E0308")
        self.reject("fn main(){ let f = unpack; let a = f(true); }", "E0277")
        self.reject("fn need<T: Read>(v:T::Value){} fn main(){need(1u8);}", "E0282")

    def test_delayed_constraints_across_multiple_calls(self):
        self.execute("""
            fn value<A:Read<Value=V>,V>(p:A)->V { p.read() }
            fn head<I:IntoIterator<Item=V>,V>(i:I)->Option<V>{i.into_iter().next()}
            fn apply<T,F:FnOnce(T)->V,V>(x:T,f:F)->V{f(x)}
            fn main(){
                let a=value;
                let b=head;
                let c=apply;
                let n=a(Packet(255u8));
                let v=c(4u16,|x:u16|Some(x));
                println!("{} {:?} {:?}",n.wrapping_add(1),b([false,true]),v);
            }
        """, ["0 Some(false) Some(4)"])

    def test_callback_before_or_after_its_input(self):
        self.execute("""
            fn transform<I,U,F>(items:I,f:F)->Vec<U>
                where I:IntoIterator,F:FnMut(I::Item)->U {
                items.into_iter().map(f).collect()
            }
            fn lift<P:Read,F:Fn(P::Value)->U,U>(f:F,p:P)->U{f(p.read())}
            fn main(){
                let mut count=0u16;
                let ys=transform([2u16,3],|x|{count+=x;count});
                let xs=transform([Packet(2u8),Packet(3u8)],unpack);
                let z=lift(|x|x.wrapping_add(1),Packet(255u8));
                let nested=lift(unpack,Packet(Packet(12u32)));
                println!("{:?} {:?} {} {} {}",ys,xs,z,nested,count);
            }
        """, ["[2, 5] [2, 3] 0 12 5"])
        self.reject("fn f<T:Read,F:Fn(T::Missing)>(x:T,f:F){} fn main(){}", "E0220")
        self.reject("""
            fn act<T:Read,F:Fn(T::Value)->T::Value>(x:T,f:F)->T::Value{f(x.read())}
            fn main(){act(Packet(5u8),|_|true);}
        """, "E0308")

    def test_transitive_bounds_and_ambiguous_projections(self):
        chain = """
            fn last<C:Read<Value=B::Value>,A:Read,B:Read<Value=A::Value>>
                (_a:A,_b:B,c:C)->A::Value { c.read() }
        """
        self.execute(chain + """
            fn main(){
                let f=last;
                println!("{}",f(Packet(1u8),Packet(2u8),Packet(3u8)));
            }
        """, ["3"])
        self.reject(chain + "fn main(){last(Packet(1u8),Packet(2u8),Packet(false));}", "E0271")
        self.reject("""
            fn invalid<A:Read<Value=B::Value>,B:Read<Value=A::Value>>(){} fn main(){}
        """, "E0391")
        self.reject("""
            trait Other {type Value;}
            fn f<T:Read+Other,F:Fn(T::Value)>(x:T,f:F){} fn main(){}
        """, "E0221")

    def test_function_items_in_combinators_and_methods(self):
        self.execute("""
            struct Handle<T>(T);
            impl<A:Read> Handle<A>{fn unwrap(self)->A::Value {self.0.read()}}
            fn main(){
                let read=unpack;
                let x=Some(Packet(17u16)).map(read);
                let y=vec![Packet(true)].into_iter().map(unpack).collect::<Vec<_>>();
                let z=Handle(Packet(7u32)).unwrap();
                println!("{:?} {:?} {}",x,y,z);
            }
        """, ["Some(17) [true] 7"])

    def test_consuming_and_repeatable_callbacks(self):
        self.execute("""
            fn sum<I:IntoIterator,F:FnMut(u8,I::Item)->u8>(xs:I,f:F)->u8{
                xs.into_iter().fold(0u8,f)
            }
            fn forward<G:Fn(u8,u8)->u8>(g:G)->u8{sum([2u8,3],g)}
            fn once<F:FnOnce(u8)->String>(f:F)->Option<String>{Some(1u8).map(f)}
            fn main(){
                let text=String::from("done");
                println!("{} {:?}",forward(|x,y|x+y),once(move |_|text));
            }
        """, ['5 Some("done")'])
        self.reject("fn twice<F:FnOnce()>(f:F){f();f();}fn main(){}", "E0382")
        self.reject("""
            fn bad<F:Fn(i32)->i32>(f:F){}
            fn main(){let mut s=0;bad(|v|{s+=v;s});}
        """, "E0525")
        self.reject("""
            fn main(){let s=String::new();let a=[1,2].into_iter().map(move |_|s);}
        """, "E0525")
        self.reject("""
            fn main(){
                let mut s=0;let f=|v:i32|{s+=v;s};
                let a=[1].into_iter().map(f);let b=[2].into_iter().map(f);
            }
        """, "E0382")
        self.reject("fn main(){let x=Some(1u8).map(|v:&u8|*v);}", "E0308")
