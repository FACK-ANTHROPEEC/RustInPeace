//@ error: E0503
fn main() {
    let mut x = 7;
    let r = &mut x;
    let y = x;
    *r = y + 1;
}
