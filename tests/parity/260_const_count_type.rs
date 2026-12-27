//@ error: E0308
const N: i32 = 3;
fn main() { let xs = [1; N]; println!("{xs:?}"); }
