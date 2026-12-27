//@ error: E0502
use std::collections::VecDeque;
fn main() {
    let mut q = VecDeque::from([1, 2, 3]);
    let first = q.front().unwrap();
    q.push_back(4);
    println!("{}", first);
}
