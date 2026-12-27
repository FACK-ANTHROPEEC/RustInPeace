//@ panic: no entry found for key
use std::collections::HashMap;
fn main() {
    let mut m = HashMap::new();
    m.insert(4, 5);
    println!("{}", m[&3]);
}
