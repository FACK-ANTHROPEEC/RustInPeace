//@ error: E0308
fn main() {
    let id = |n| n;
    println!("{} {}", id(1), id(true));
}
