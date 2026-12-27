//@ error: E0499
fn main() {
    let mut v = vec![2, 3];
    let (head, tail) = v.split_at_mut(1);
    v.push(4);
    println!("{:?} {:?}", head, tail);
}
