//@ error: E0502
fn main() {
    let mut values = vec![1, 2, 3];
    values.sort_by(|a, b| {
        println!("{}", values.len());
        a.cmp(b)
    });
}
