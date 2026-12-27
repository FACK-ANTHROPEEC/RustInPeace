//@ error: E0391
type A = Vec<B>;
type B = Box<A>;
fn main() {}
