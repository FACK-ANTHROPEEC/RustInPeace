//@ error: E0499
use std::collections::VecDeque;
fn main() {
    let mut q = VecDeque::from([1, 2]);
    q.push_back(q.pop_front().unwrap());
}
