use std::collections::*;
fn main() {
    let mut scores = HashMap::new();
    scores.insert(vec![3, 4], 7);
    println!("{}", scores[&vec![3, 4]]);
    let mut names = BTreeMap::new();
    names.insert(String::from("a"), 6);
    println!("{}", names["a"]);
}
