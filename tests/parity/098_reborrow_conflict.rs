//@ error: E0506
fn main() {
    let mut value = 1;
    let parent = &mut value;
    let inner = &mut *parent;
    *parent = 2;
    *inner += 3;
}
