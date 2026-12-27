use std::collections::BTreeMap;

fn main() {
    let mut items = BTreeMap::new();
    items.insert(2, 10);
    items.insert(1, 20);
    for (key, value) in &mut items { *value += *key; }
    for (&key, &value) in &items { println!("{key} {value}"); }
}
