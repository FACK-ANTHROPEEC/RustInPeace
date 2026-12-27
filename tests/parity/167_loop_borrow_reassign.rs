//@ error: E0506
fn main() {
    let mut x = 1;
    let r;
    loop { r = &x; break; }
    x = 2;
    println!("{}", r);
}
