//@ error: E0506
fn main() {
    let mut x = 10;
    let old = &x;
    x = 20;
    println!("{old}");
}
