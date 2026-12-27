use std::collections::BTreeMap;
fn main() {
    let mut m = BTreeMap::new();
    m.insert(3, 6);
    m.insert(4, 7);
    println!("{}", m[&3u8]);
    let keys: Vec<u8> = m.keys().copied().collect();
    println!("{keys:?}");
}
