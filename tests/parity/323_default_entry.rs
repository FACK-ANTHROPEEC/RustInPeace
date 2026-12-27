use std::collections::BTreeMap;
fn main() {
    let mut data: BTreeMap<i32, Vec<usize>> = BTreeMap::new();
    for n in 0..4usize {
        data.entry((n % 2) as i32).or_default().push(n);
    }
    println!("{data:?}");
}
