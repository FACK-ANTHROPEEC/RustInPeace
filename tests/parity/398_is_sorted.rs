fn main() {
    let xs = [3, 3, 2];
    println!("{} {} {}", xs.is_sorted(), xs.is_sorted_by(|a, b| a >= b),
             xs.is_sorted_by_key(|a| -*a));
    let mut floats = [3.5, 1.0, 2.0];
    floats.sort_by(|a, b| a.partial_cmp(b).unwrap());
    println!("{floats:?}");
}
