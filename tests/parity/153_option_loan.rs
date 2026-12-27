//@ error: E0506
fn main() {
    let mut n = 9;
    let r = &n;
    let cached = Some(r);
    n = 8;
    println!("{:?}", cached);
}
