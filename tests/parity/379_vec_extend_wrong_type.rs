//@ error: E0277
fn main() {
    let mut values: Vec<u8> = vec![1];
    values.extend(vec![2i32]);
}
