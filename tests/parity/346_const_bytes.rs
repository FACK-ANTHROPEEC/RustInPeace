const DATA: &[u8] = b"xyz\xff";
const SIZE: usize = DATA.len();
const BYTE: u8 = DATA[SIZE - 1];
fn main() { println!("{SIZE} {BYTE} {DATA:?}"); }
