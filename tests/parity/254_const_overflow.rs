//@ error: E0080
//@ release
const N: u8 = 255 + 1;
fn main() { println!("{N}"); }
