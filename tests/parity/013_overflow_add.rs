//@ panic: attempt to add with overflow
fn add8(a: u8, b: u8) -> u8 { a + b }
fn main() {
    println!("before");
    let x = add8(255, 1);
    println!("{}", x);
}
