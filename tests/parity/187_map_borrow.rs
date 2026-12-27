//@ error: E0502
use std::collections::BTreeMap;
fn main() {
    let mut counts = BTreeMap::<i32, i32>::new();
    let keys = counts.keys();
    counts.insert(1, 2);
    println!("{}", keys.count());
}
