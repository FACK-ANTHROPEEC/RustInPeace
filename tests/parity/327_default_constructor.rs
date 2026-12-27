fn main() {
    let mut groups: std::collections::BTreeMap<u8, Vec<u8>> =
        std::collections::BTreeMap::new();
    for i in 0..5u8 {
        groups.entry(i % 2).or_insert_with(Vec::new).push(i);
    }
    println!("{groups:?}");
}
