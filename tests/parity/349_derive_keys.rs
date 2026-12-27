use std::collections::{HashMap, HashSet};

#[derive(PartialEq, Eq, Hash)]
struct Key { name: String, path: Vec<u8> }

fn key() -> Key {
    Key { name: "item".to_string(), path: vec![1, 2] }
}

fn main() {
    let mut index = HashMap::new();
    index.insert(key(), 4);
    println!("{:?}", index.get(&key()));
    let mut seen = HashSet::new();
    println!("{}", seen.insert(key()));
    println!("{}", seen.insert(key()));
}
