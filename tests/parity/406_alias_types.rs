use std::collections::BTreeMap as Dict;
use std::string::String as Text;
use std::vec::Vec as List;

fn main() {
    let mut scores: Dict<Text, List<i32>> = Dict::new();
    scores.insert(Text::from("a"), List::new());
    scores.get_mut("a").unwrap().push(3);
    println!("{scores:?}");
}
