const HEAD: &[u8; 4] = b"Rust";
fn main() {
    let mut data = *HEAD;
    data[0] = b'r';
    println!("{HEAD:?} {data:?}");
}
