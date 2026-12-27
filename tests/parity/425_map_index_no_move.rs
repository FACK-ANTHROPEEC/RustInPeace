//@ error: E0507
use std::collections::BTreeMap;
fn main() {
    let mut items = BTreeMap::new();
    items.insert(4, String::from("hello"));
    let name = items[&4];
    println!("{name}");
}
