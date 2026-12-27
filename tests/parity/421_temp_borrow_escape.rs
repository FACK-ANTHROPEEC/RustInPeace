//@ error: E0716
fn main() {
    let v = None.get_or_insert(42);
    println!("{}", v);
}
