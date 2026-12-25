//@ error: E0046
// default methods may be omitted, required methods may not.
trait A { fn a(&self) -> i64; fn d(&self) -> i64 { 5 } }
struct S {}
impl A for S {}
fn main() {}
