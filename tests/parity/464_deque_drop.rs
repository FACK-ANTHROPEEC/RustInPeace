use std::collections::VecDeque;

struct Trace(i32);

impl Drop for Trace {
    fn drop(&mut self) {
        println!("drop {}", self.0);
    }
}

fn main() {
    let mut q = VecDeque::from([Trace(1), Trace(2), Trace(3)]);
    q.push_front(Trace(0));
    drop(q.pop_back());
    q.truncate(2);
    q.push_back(Trace(4));
    let mut tail = q.split_off(1);
    q.clear();
    tail.push_back(Trace(5));
    for item in tail {
        println!("using {}", item.0);
        break;
    }
}
