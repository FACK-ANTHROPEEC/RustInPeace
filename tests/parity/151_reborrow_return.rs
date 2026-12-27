//@ error: E0503
fn edit(x: &mut i32) -> &mut i32 { x }
fn main() {
    let mut x = 1;
    let outer = &mut x;
    let inner = edit(outer);
    *outer += 1;
    *inner += 2;
}
