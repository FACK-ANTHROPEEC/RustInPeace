//@ error: E0308
fn main() {
    let mut values = vec![1, 2];
    values.sort_by(|a, b| a < b);
}
