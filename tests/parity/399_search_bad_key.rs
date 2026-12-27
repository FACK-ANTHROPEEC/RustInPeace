//@ error: E0308
fn main() {
    let xs = [1u16, 2, 3];
    println!("{:?}", xs.binary_search(&3i32));
}
