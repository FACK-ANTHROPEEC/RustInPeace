//@ error: E0308
const N: i32 = if true { 1 } else { false };
fn main() { println!("{N}"); }
