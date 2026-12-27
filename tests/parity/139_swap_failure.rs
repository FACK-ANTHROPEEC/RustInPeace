//@ panic: index out of bounds
fn main() {
    let mut v = vec![1, 2];
    v.swap(0, 3);
}
