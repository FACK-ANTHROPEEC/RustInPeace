//@ error: E0308
fn main() { println!("{:>n$}", 5, n = -3i32); }
