fn main() {
    let mut x = None::<i32>;
    *x.get_or_insert(3) += 5;
    if let Some(n) = x.as_mut() { *n += 2; }
    let old = x.replace(4);
    let next = x.take();
    println!("{:?} {:?} {:?}", old, next, x);
    let mut y = Some(String::from("text"));
    let length = y.as_ref().map(|s| s.len());
    println!("{:?} {:?}", length, y.take());
}
