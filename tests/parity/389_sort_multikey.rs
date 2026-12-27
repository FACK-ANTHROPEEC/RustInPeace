fn main() {
    let mut rows = vec![(3, 2), (2, 3), (3, 1), (2, 2)];
    rows.sort_by(|a, b| b.0.cmp(&a.0).then_with(|| a.1.cmp(&b.1)));
    println!("{rows:?}");
    rows[1..].sort_by(Ord::cmp);
    println!("{rows:?}");
}
