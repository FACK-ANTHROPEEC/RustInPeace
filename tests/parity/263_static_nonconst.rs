//@ error: E0015
fn get() -> i32 { 42 }
static X: i32 = get();
fn main() { println!("{X}"); }
