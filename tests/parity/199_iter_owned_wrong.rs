//@ error: E0277
fn main() {
    let v = vec![1, 2, 3];
    let _items = v.iter().collect::<Vec<i32>>();
}
