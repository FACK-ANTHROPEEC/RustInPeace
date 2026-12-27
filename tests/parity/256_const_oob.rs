//@ error: E0080
const N: i32 = [1, 2, 3][9];
fn main() { println!("{N}"); }
