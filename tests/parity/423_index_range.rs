//@ error: E0277
fn main() {
    let v = vec![1, 2, 3, 4];
    println!("{:?}", &v[1u8..3u8]);
}
