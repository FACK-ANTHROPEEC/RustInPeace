//@ error: E0261
fn identity(x: &'a i32) -> &'a i32 { x }
fn main() {}
