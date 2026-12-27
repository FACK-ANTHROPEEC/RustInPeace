//@ error: E0382
use std::collections::VecDeque;
fn main() {
    let mut q = VecDeque::new();
    let name = String::from("job");
    q.push_front(name);
    println!("{}", name);
}
