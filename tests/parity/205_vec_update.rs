fn main() {
    let mut a = vec![1, 2, 3];
    let mut b = vec![4, 5];
    a.insert(1, 7);
    a.append(&mut b);
    let old = a.swap_remove(0);
    let next = a.remove(2);
    println!("{} {} {:?} {:?}", old, next, a, b);
    a.resize(7, 4);
    a.truncate(6);
    a.retain(|n| *n % 2 == 0);
    a.retain_mut(|n| { *n += 2; *n > 4 });
    println!("{:?}", a);
}
