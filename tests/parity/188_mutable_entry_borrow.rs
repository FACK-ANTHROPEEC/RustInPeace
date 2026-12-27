//@ error: E0499
use std::collections::HashMap;
fn main() {
    let mut counts = HashMap::<i32, i32>::new();
    let slot = counts.entry(1).or_insert(0);
    counts.insert(2, 3);
    *slot += 1;
}
