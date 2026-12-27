//@ error: E0502
fn main() {
    let mut v = vec![1, 2, 3];
    let chunks = v.chunks(2);
    v.push(4);
    println!("{}", chunks.count());
}
