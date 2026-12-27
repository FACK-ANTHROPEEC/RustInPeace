use std::collections::HashSet;
fn main() {
    let mut seen = HashSet::new();
    seen.insert([1, 2]);
    println!("{}", seen.contains(&[1, 2]));
    println!("{}", seen.remove(&[1, 2]));
}
