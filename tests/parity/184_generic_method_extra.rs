//@ error: E0107
fn main() {
    let v = vec![1, 2, 3];
    println!("{}", v.len::<u8>());
}
