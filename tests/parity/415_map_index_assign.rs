//@ error: E0594
use std::collections::HashMap;
fn main() {
    let mut m = HashMap::new();
    m.insert(4, 5);
    m[&4] = 10;
}
