use std::cmp::Reverse;
use std::collections::BTreeMap;

fn main() {
    let mut scores = vec![(3, 2), (2, 3), (3, 1), (2, 2)];
    scores.sort_by_key(|x| (Reverse(x.0), x.1));
    println!("{scores:?}");
    let mut map = BTreeMap::new();
    map.insert(Reverse(3), "a");
    map.insert(Reverse(6), "b");
    println!("{map:?}");
}
