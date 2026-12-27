//@ error: E0502
fn main() {
    let mut v = vec![1, 2, 3];
    let refs = v.iter().collect::<Vec<_>>();
    v.push(4);
    println!("{:?}", refs);
}
