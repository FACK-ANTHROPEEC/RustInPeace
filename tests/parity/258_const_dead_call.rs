//@ error: E0015
fn ordinary() -> i32 { 4 }
const N: i32 = if true { 1 } else { ordinary() };
fn main() { println!("{N}"); }
