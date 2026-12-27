use std::collections::VecDeque;

fn capacity() -> usize {
    println!("capacity");
    8
}

fn main() {
    let mut q = VecDeque::with_capacity(capacity());
    q.extend(1..5);
    q.push_front(0);
    q.insert(2, 7);
    q.rotate_right(2);
    q.swap(0, 1);
    let mut tail = q.split_off(3);
    println!("{q:?} {tail:?}");
    q.append(&mut tail);
    println!("{:?} {:?}", q.remove(2), q.remove(99));
    println!("{:?} {:?}", q.swap_remove_front(1), q.swap_remove_back(1));
    println!("{q:?} {tail:?}");
    println!("{:?} {:?} {:?}", q.pop_back(), q.pop_front(), q.pop_back());
    println!("{:?} {:?}", q.front(), q.back());
}
