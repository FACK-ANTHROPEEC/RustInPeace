"""Cross-operand type constraints, independent of evaluation order."""
import subprocess
import sys
import unittest

from rustinpeace import check_source
from rustinpeace.diagnostics import CompileError


PICK = "fn pick<T>(x:T, _y:T)->T { x }"
APPLY = "fn apply<T,U,F:Fn(T)->U>(f:F, x:T)->U { f(x) }"
IDENTITY = "fn identity<T>(x:T)->T { x }"
POINTERS = """
    fn inc(x:u8)->u8 { x+1 }
    fn dec(x:u8)->u8 { x-1 }
    fn select(up:bool)->fn(u8)->u8 {
        println!("choose");
        if up { inc } else { dec }
    }
    struct Handler { apply:fn(u8)->u8 }
"""


class CallConstraintTests(unittest.TestCase):
    def statements(self, declarations, body):
        source = declarations + " fn main() {" + body + "}"
        return check_source(source).hir.fns["main"].body.stmts

    def reject(self, declarations, body, code):
        with self.assertRaises(CompileError) as caught:
            self.statements(declarations, body)
        errors = getattr(caught.exception, "errors", [caught.exception])
        self.assertIn(code, [error.code for error in errors])

    def test_constraints_flow_between_nested_siblings(self):
        # Different positions supply the type of each leaf.
        for left, right, expected in [
                ("(1,2u32)", "(3u8,4)", "(u8,u32)"),
                ("Some([1,2])", "Some([3,4u16])", "Option<[u16;2]>"),
                ("[Some(1),None]", "[None,Some(2i64)]", "[Option<i64>;2]"),
                ("(1.0,2i8)", "(3f32,4)", "(f32,i8)"),
                ("Ok(1u16)", "Err(false)", "Result<u16,bool>")]:
            for a, b in ((left, right), (right, left)):
                with self.subTest(a=a, b=b):
                    stmt, = self.statements(PICK, f"let x=pick({a},{b});")
                    self.assertEqual(stmt.inferred_ty, expected)
                    self.assertEqual(stmt.value.type_bindings, {"T": expected})
                    for arg in stmt.value.args:
                        self.assertEqual(arg.ty, expected)

    def test_same_variable_in_one_parameter_and_across_parameters(self):
        src = """
            fn swap<A,B>(x:(A,B),_y:(B,A))->(B,A) { (x.1,x.0) }
            fn first<A>(x:(A,A))->A { x.0 }
        """
        x, y = self.statements(src, """
            let x=swap((1,2),(3u16,4i8));
            let y=first((5,6u32));
        """)
        self.assertEqual(x.value.type_bindings, {"A": "i8", "B": "u16"})
        self.assertEqual(y.inferred_ty, "u32")
        self.assertEqual(y.value.args[0].items[0].ty, "u32")

    def test_data_constructors_share_constraints(self):
        src = """
            struct Row<T> { first:T, last:T }
            struct Span<T>(T,T);
            enum Event<T> { Range(T,T), End }
        """
        stmts = self.statements(src, """
            let row = Row { last: 1, first: 2u16 };
            let span = Span(3,4u8);
            let event = Event::Range(5,6u32);
            let end = Event::End;
            let typed: Event<u64> = end;
        """)
        self.assertEqual([s.inferred_ty for s in stmts], [
            "Row<u16>", "Span<u8>", "Event<u32>", "Event<u64>", "Event<u64>"])
        self.reject(src, "let x=Event::Range(1u16,1u32);", "E0308")

    def test_callback_before_input_and_pattern_types_in_hir(self):
        a, b, c = self.statements(APPLY, """
            let a = apply(|v|v.len(), vec![10,20]);
            let b = apply(|pair| pair.0 + 2, (10u16,true));
            let c = apply(|[x,y]| x+y, [10,20]);
        """)
        self.assertEqual(a.value.args[0].param_types, ["Vec<i32>"])
        self.assertEqual(b.inferred_ty, "u16")
        pattern = c.value.args[0].params[0].pat
        self.assertEqual(pattern.layout.element, "i32")
        self.assertEqual(pattern.matched_ty, "[i32;2]")
        self.assertEqual([x.bound_ty for x in pattern.items], ["i32", "i32"])
        self.reject(APPLY, "let a=apply(|[x,0]|x,[3u8,4]);", "E0005")
        self.reject("", "let f=|[x,y]|x+y;", "E0282")

    def test_associated_parameter_before_owner(self):
        src = """
            trait Source { type Value; }
            struct Port<T>(T);
            impl<T> Source for Port<T> { type Value=T; }
            fn write<S:Source>(data:Option<S::Value>, _port:S)->Option<S::Value> { data }
        """
        stmt, = self.statements(src, "let a=write(Some(1),Port(2u16));")
        self.assertEqual(stmt.inferred_ty, "Option<u16>")
        self.assertEqual(stmt.value.args[0].args[0].ty, "u16")
        self.reject(src, "let a=write(Some(true),Port(2u16));", "E0308")

    def test_function_values_are_instantiated_once_per_binding(self):
        left, right, a, b, c = self.statements(IDENTITY, """
            let left=identity;
            let right=identity;
            let a=left(1);
            let b=right(false);
            let c=left(2u32);
        """)
        self.assertEqual(left.value.type_bindings, {"T": "u32"})
        self.assertEqual(right.value.type_bindings, {"T": "bool"})
        self.assertEqual([a.inferred_ty, b.inferred_ty, c.inferred_ty], ["u32", "bool", "u32"])
        self.reject(IDENTITY, "let f=identity; let x=f(true); let y=f(1u32);", "E0308")
        self.reject(IDENTITY, """
            let f=identity;
            let r=Some(&4u8);
            let x=f(Some(1u8));
            let y=f(r);
        """, "E0308")
        self.reject(IDENTITY, "let f=identity;", "E0282")
        self.reject("fn take<T:Copy>(x:T)->T {x}",
                    "let f=take; let x=f(String::new());", "E0277")

    def test_constructor_values_and_late_result_constraints(self):
        src = "struct Wrap<T>(T); enum Msg<T> { Send(T) }"
        stmts = self.statements(src, """
            let wrap=Wrap;
            let send=Msg::Send;
            let ok=Ok;
            let a: Wrap<u16>=wrap(1);
            let b: Msg<bool>=send(true);
            let c=ok(2u8);
            let d: Result<u8,bool>=c;
        """)
        self.assertEqual([s.inferred_ty for s in stmts[:3]], [
            "fn(u16)->Wrap<u16>", "fn(bool)->Msg<bool>", "fn(u8)->Result<u8,bool>"])
        self.reject(src, "let f=Wrap; let a:Wrap<u8>=f(false);", "E0308")

    def test_hints_do_not_authorize_coercions_or_reorder_moves(self):
        self.reject(PICK, "let a=pick([1,2],[3u16]);", "E0308")
        self.reject(PICK, "let a=pick((1,true),(2u16,0));", "E0308")
        self.reject(PICK, "let s=String::new(); let a=pick(s,s);", "E0382")
        self.reject(PICK, "let mut n=1; let p=&mut n; let a=pick(p,p);", "E0382")
        with self.assertRaisesRegex(CompileError, "literal out of range"):
            self.statements(PICK, "let a=pick(Some(256),Some(0u8));")

    def test_indirect_call_rejections(self):
        self.reject("", "let x=1; let f:fn(i32)->i32=|y|x+y;", "E0308")
        self.reject("fn make()->fn(i32)->i32 { let x=1; move |y|x+y }", "", "E0308")
        self.reject(POINTERS, "let a=select(true)(false);", "E0308")
        self.reject(POINTERS, "let a=select(true)();", "E0061")
        self.reject(POINTERS, "let a=select(true)(2)(3);", "E0618")
        self.reject("", "let a=(|x:bool|x)(4u8);", "E0308")
        self.reject("", "let a=(|v|v.len())(vec![1,2]);", "E0282")
        self.reject("", """
            let text=String::from("ab");
            let owned=(move ||text)();
            println!("{}",text);
        """, "E0382")

    def test_callable_operands_precede_arguments(self):
        source = POINTERS + """
            fn main() {
                let a = select(true)({println!("input");3});
                let mut f:fn(u8)->u8 = inc;
                let b = f({f=dec; 3});
                let c = f(3);
                let handler = Handler {apply:inc};
                let d = (handler.apply)(c);
                let table:[fn(u8)->u8;2] = [inc,dec];
                let e = table[1](d);
                let result = (|n| n+1)(e);
                println!("{} {} {} {} {} {}",a,b,c,d,e,result);
            }
        """
        self.run_script(source, ["choose", "input", "4 4 2 3 2 3"])

    def test_generated_script_evaluates_each_argument_once(self):
        source = PICK + APPLY + """
            fn source(n:u8)->(u8,bool) { println!("{}",n); (n,true) }
            fn main() {
                let tuple = pick(source(4), source(7));
                let sum = apply(|[x,y]| x+y, [tuple.0, 3u8]);
                let make = Some;
                println!("{}", make(sum).unwrap());
            }
        """
        self.run_script(source, ["4", "7", "7"])

    def run_script(self, source, expected):
        for release in (False, True):
            with self.subTest(release=release):
                script = check_source(source, release=release).emit_python()
                run = subprocess.run([sys.executable, "-I", "-S", "-"], input=script,
                                     capture_output=True, text=True, timeout=10)
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertEqual(run.stdout.splitlines(), expected)
