//@ error: E0515
fn bad<'a>(value: i32) -> &'a i32 { &value }
fn main() {}
