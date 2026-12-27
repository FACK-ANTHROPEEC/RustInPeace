//@ error: E0277
fn main() {
    let data = [1, 2, 3];
    let n = 1i32;
    println!("{:?}", data.get(n));
}
