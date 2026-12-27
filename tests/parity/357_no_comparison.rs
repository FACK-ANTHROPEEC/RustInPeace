//@ error: E0369
struct Item(u8);
fn main() { println!("{}", Item(1) == Item(1)); }
