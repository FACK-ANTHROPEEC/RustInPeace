//@ error: E0416
fn main() {
    let (n, n) = (1, 2);
    println!("{}", n);
}
