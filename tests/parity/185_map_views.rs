use std::collections::BTreeMap;
fn main() {
    let mut m = BTreeMap::<i32, i32>::new();
    m.insert(3, 9);
    m.insert(1, 1);
    m.insert(2, 4);
    println!("{:?}", m);
    for n in m.values_mut() { *n += 1; }
    if let Some(n) = m.get_mut(&2) { *n += 7; }
    println!("{:?} {:?}", m.keys().collect::<Vec<_>>(), m.values().collect::<Vec<_>>());
    println!("{:?} {:?} {}", m.insert(2, 6), m.remove(&2), m.contains_key(&2));
    m.clear();
    println!("{} {}", m.len(), m.is_empty());
}
