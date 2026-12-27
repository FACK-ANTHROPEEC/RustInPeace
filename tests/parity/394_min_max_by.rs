fn main() {
    let rows = [(3, 2), (3, 3), (1, 4), (1, 6)];
    println!("{:?}", rows.iter().max_by(|a, b| a.0.cmp(&b.0)));
    println!("{:?}", rows.iter().min_by(|a, b| a.0.cmp(&b.0)));
    println!("{:?}", (0..5).max_by(|a, b| b.cmp(a)));
}
