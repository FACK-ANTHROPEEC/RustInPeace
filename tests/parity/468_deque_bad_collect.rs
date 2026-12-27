//@ error: E0277
use std::collections::VecDeque;
fn main() {
    let q = VecDeque::from([3, 5]);
    let _: VecDeque<i32> = q.iter().collect();
}
