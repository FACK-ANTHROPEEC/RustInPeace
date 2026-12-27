//@ error: E0381
fn main() {
    let n: i32;
    while false { n = 1; break; }
    println!("{}", n);
}
