use std::collections::VecDeque;

fn main() {
    let mut q = VecDeque::from([4, 3, 7, 8]);
    *q.front_mut().unwrap() += 10;
    *q.back_mut().unwrap() *= 2;
    q[1] *= 3;
    *q.get_mut(2).unwrap() += 1;
    println!("{q:?} {:?} {:?}", q.get(9), q.front());
    for value in &mut q {
        *value -= 1;
    }
    q.make_contiguous().sort();
    assert_eq!(q, [7, 8, 13, 15]);
    println!("{q:?} {:?} {}", q.binary_search(&13), q.contains(&9));
}
