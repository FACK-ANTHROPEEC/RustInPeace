use std::collections::BTreeMap;

fn key() -> i32 {
    println!("key");
    1
}

fn main() {
    let mut names: BTreeMap<i32, String> = BTreeMap::new();
    names.entry(key()).or_default().push_str("first");
    names.entry(key()).or_default().push('!');
    println!("{names:?}");
}
