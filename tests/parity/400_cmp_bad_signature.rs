//@ error: E0631
fn main() {
    let mut xs = vec![3, 1, 5];
    xs.sort_by(|a: i32, b: i32| a.cmp(&b));
}
