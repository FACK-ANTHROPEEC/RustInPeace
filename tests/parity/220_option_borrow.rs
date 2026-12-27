//@ error: E0499
fn main() {
    let mut x = Some(2);
    let p = x.get_or_insert(5);
    x.take();
    println!("{}", p);
}
