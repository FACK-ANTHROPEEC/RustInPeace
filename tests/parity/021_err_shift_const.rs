//@ error: *
fn main() {
    let x: u8 = 1u8 << 9;
    println!("{}", x);
}
