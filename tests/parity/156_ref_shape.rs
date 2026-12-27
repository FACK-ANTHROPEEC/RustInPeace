//@ error: E0308
fn modify(n: &mut i32) { *n += 1; }
fn main() {
    let x = 1;
    modify(&x);
}
