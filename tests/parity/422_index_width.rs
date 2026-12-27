//@ error: E0277
fn main() {
    let v = [1, 2, 3];
    let x = 1i32;
    println!("{}", v[x]);
}
