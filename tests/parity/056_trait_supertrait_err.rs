//@ error: E0277
// implementing a subtrait requires the supertrait as well.
trait A { fn a(&self) -> i64; }
trait B: A { fn b(&self) -> i64 { self.a() + 1 } }
struct S {}
impl B for S { fn b(&self) -> i64 { 0 } }
fn main() {}
