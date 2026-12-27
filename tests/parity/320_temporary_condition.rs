fn main() {
    let mut rows = vec![1, 2];
    if rows.last() != Some(&3) { rows.push(3); }
    println!("{rows:?}");
}
