fn main() {
    let xs = [1, 3, 6, 9];
    for x in [0, 1, 3, 5, 9, 10] {
        println!("{:?}", xs.binary_search(&x));
    }
    let scores = vec![(1, 9), (2, 8), (4, 7)];
    println!("{:?}", scores.binary_search_by_key(&3, |s| s.0));
    println!("{:?}", scores.binary_search_by(|s| 8.cmp(&s.1)));
}
