//@ error: E0384
fn main() {
    let x;
    if true { x = 1; }
    x = 2;
    println!("{}", x);
}
