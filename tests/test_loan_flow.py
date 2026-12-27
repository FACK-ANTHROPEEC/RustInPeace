"""Regression tests for live holders, projection and reborrowing across joins."""
import unittest

from rustinpeace.compiler import check_source
from rustinpeace.diagnostics import CompileError


class LoanFlowTests(unittest.TestCase):
    def accepted(self, body):
        check_source("fn main() {" + body + "}").emit_python()

    def rejected(self, code, body):
        with self.assertRaises(CompileError) as ctx:
            self.accepted(body)
        self.assertIn(code, [e.code for e in getattr(ctx.exception, "errors", [ctx.exception])])

    def test_last_use_can_be_assignment_operand(self):
        for action in ("x = *p + 1;", "x += *p;"):
            with self.subTest(action=action):
                self.accepted("let mut x=1; let p=&mut x;" + action + 'println!("{}", x);')
        start = "let mut x=1; let q=&mut x; let p=&*q; *q=*p+3;"
        self.accepted(start + 'println!("{}", x);')
        self.rejected("E0506", start + 'println!("{}", p);')

    def test_only_definite_rebinding_expires_old_loan(self):
        start = "let mut x=1; let y=2; let mut r=&x; x=3;"
        end = 'println!("{}", r);'
        self.accepted(start + "if true {r=&y;} else {r=&y;}" + end)
        self.accepted(start + "match true {true=>{r=&y;}, false=>return}" + end)
        self.rejected("E0506", start + "if true {r=&y;}" + end)

    def test_return_does_not_reach_continuation(self):
        start = "let mut x=1; let r=&x;"
        end = 'println!("{}", r);'
        self.accepted(start + "if true {x=2;return;}" + end)
        self.rejected("E0506", start + "if true {x=2;} else {return;}" + end)

    def test_nested_expression_keeps_future_reads_alive(self):
        start = "let mut x=1; let p=&x;"
        for suffix in (
            "let z={x=2; 3} + *p;",
            "let z=({x=2; 3}, *p);",
            "let z=(p, {x=2; 3});",
            'if {x=2; true} {println!("{}",p);}',
            'if let Some(n)={x=2; Some(3)} {println!("{}",p);}',
            'match {x=2; true} {true=>println!("{}",p), false=>{}}',
            'match true {true if {x=2; false}=>{}, _=>println!("{}",p)}',
        ):
            with self.subTest(suffix=suffix):
                self.rejected("E0506", start + suffix)

    def test_shadowed_holder_has_independent_liveness(self):
        start = "let mut x=1; let mut y=2; let r=&x;"
        self.accepted(start + 'let r=*r; x=2; println!("{}",r);')
        self.accepted(start + '{let r=*r; x=2; println!("{}",r);}')
        self.accepted(start + '{let r=&y; println!("{}",r); y=3;} println!("{}",r);')
        self.rejected("E0506", start + '{let r=*r; x=2;} println!("{}",r);')
        self.rejected("E0506", start + '{let mut r=&x; r=&y;} x=2; println!("{}",r);')

    def test_typed_branch_reborrows_untyped_branch_moves(self):
        start = "let mut x=1; let mut y=2; let a=&mut x; let b=&mut y;"
        for rhs in ("if true {a} else {b}", "match true {true=>a, false=>b}"):
            with self.subTest(rhs=rhs):
                typed = start + "let r:&mut i32=" + rhs + ";"
                self.accepted(typed + '*r=2; println!("{} {}",a,b);')
                self.rejected("E0506", typed + '*b=2; println!("{}",r);')
                self.rejected("E0382", start + "let r=" + rhs + '; println!("{}",a);')

    def test_pointer_assignment_keeps_original_referent_borrowed(self):
        start = "let mut x=1; let mut y=2; let mut r=&mut x; let v=&mut *r; r=&mut y;"
        self.accepted(start + '*r=4; println!("{}",v);')
        self.rejected("E0506", start + 'x=4; println!("{}",v);')
        self.rejected("E0506", "let mut x=1; let mut y=2; let mut r=&mut x;"
                      'let ptr=&r; r=&mut y; println!("{}",ptr);')

    def test_shared_layer_blocks_nested_writes(self):
        start = "let mut x=1; let a=&mut x; let mut b=&a; let c=&mut b;"
        self.rejected("E0594", start + "***c=2;")
        self.rejected("E0596", start + "let d=&mut ***c;")
        self.accepted("let mut x=1; let mut a=&mut x; let b=&mut a; **b=2;")

    def test_field_projection_can_release_sibling_loan(self):
        start = "let mut x=1; let y=2; let r=(&x,&y);"
        for bind in ("let keep=r.1;", "let (_,keep)=r;"):
            self.accepted(start + bind + 'x=3; println!("{}",keep);')
        self.rejected("E0506", start + 'let keep=r.0; x=3; println!("{}",keep);')

    def test_assigned_reference_flows_to_slot(self):
        start = "let x=1; let mut y=2;"
        for install, read in (
            ("let mut a=(&x,&x); a.0=&y;", "a.0"),
            ("let mut a=[&x,&x]; a[0]=&y;", "a[0]"),
            ("let mut a=&x; let r=&mut a; *r=&y;", "a"),
            ("let mut a=(&x,&x); let r=&mut a; r.0=&y;", "a.0"),
            ("let mut a=[&x,&x]; let r=&mut a; r[1]=&y;", "a[1]"),
        ):
            with self.subTest(install=install):
                self.rejected("E0506", start + install + 'y=3; println!("{}",' + read + ');')
                self.accepted(start + install + 'println!("{}",' + read + '); y=3;')

    def test_indirect_store_cannot_escape_block(self):
        self.rejected("E0597", "let x=1; let mut a=&x;"
                      '{let y=2; let r=&mut a; *r=&y;} println!("{}",a);')
