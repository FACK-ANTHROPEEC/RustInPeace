//@ error: E0072
enum List { Cons(i32, List), Nil }
fn main() {}
