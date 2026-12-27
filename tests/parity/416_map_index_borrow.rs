//@ error: E0502
use std::collections::HashMap;
fn main() {
    let mut m = HashMap::new();
    m.insert(4, 5);
    let value = &m[&4];
    m.insert(3, 6);
    println!("{}", value);
}
