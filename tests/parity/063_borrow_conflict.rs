//@ error: E0502
// mutable borrow while an immutable borrow is still live.
fn main() {
    let mut x = 1;
    let r = &x;
    let m = &mut x;
    *m += 1;
    println!("{}", r);
}
