use std::collections::BTreeMap;

#[derive(Debug, PartialEq, Eq, PartialOrd, Ord)]
struct Key(i32);

fn main() {
    let entries = vec![(Key(9), 3), (Key(7), 2), (Key(7), 1)];
    let map: BTreeMap<_, _> = entries.into_iter().collect();
    println!("{map:?}");
    println!("{:?}", map.get(&Key(7)));
}
