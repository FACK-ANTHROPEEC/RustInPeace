//@ error: E0502
fn main() {
    let mut values = vec![7, 8];
    let item = &mut values[0];
    println!("{}", values[1]);
    *item += 1;
}
