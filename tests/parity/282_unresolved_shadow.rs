//@ error: E0282
fn main() {
    let a = Vec::new();
    let a = 42;
    println!("{a}");
}
