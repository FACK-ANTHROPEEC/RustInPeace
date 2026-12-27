//@ error: E0502
fn main() {
    let mut rows = vec![1, 2];
    if let Some(last) = rows.last() {
        rows.push(3);
        println!("{last}");
    }
}
