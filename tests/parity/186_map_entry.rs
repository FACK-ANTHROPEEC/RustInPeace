use std::collections::{HashMap, HashSet};
fn main() {
    let mut counts = HashMap::<String, i32>::new();
    for word in ["one", "two", "two"] {
        counts.entry(word.to_string()).and_modify(|n| *n += 1).or_insert(1);
    }
    let n = counts.get_mut("two").unwrap();
    *n += 1;
    println!("{:?} {:?} {:?}", counts.get("one"), counts.get("two"), counts.get("three"));
    let mut seen = HashSet::<i32>::new();
    println!("{} {} {} {}", seen.insert(2), seen.insert(2), seen.remove(&2), seen.is_empty());
}
