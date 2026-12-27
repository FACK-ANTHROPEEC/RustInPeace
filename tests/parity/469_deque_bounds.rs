//@ panic: Out of bounds access
use std::collections::VecDeque;
fn main() {
    let q = VecDeque::from([1, 2]);
    println!("{}", q[2]);
}
