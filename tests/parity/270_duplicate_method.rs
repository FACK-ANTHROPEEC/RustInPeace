//@ error: E0592
struct A;
impl A { fn size(&self) -> usize { 0 } }
impl A { fn size() -> usize { 1 } }
fn main() {}
