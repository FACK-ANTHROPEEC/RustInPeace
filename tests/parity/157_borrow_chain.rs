//@ error: E0502
fn main() {
    let mut values = vec![10, 20, 30];
    let next = values.iter().map(|n| n + 1);
    values.push(40);
    println!("{}", next.count());
}
