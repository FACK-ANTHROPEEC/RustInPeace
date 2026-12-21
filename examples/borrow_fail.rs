// Nope: a shared borrow is still alive when `push` wants a mutable one.
fn main() {
    let mut v: Vec<i64> = Vec::new();
    let r = &v;
    v.push(1);
    println!("{:?}", r);
}
