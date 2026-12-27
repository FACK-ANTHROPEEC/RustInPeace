struct A;
impl A { fn first() -> i32 { A::later() + 1 } }
impl A { fn later() -> i32 { 41 } }
fn A_first() -> i32 { 5 }
fn main() { println!("{} {}", A::first(), A_first()); }
