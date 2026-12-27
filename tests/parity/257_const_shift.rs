//@ error: E0080
const N: u8 = 1 << 8;
fn main() { println!("{N}"); }
