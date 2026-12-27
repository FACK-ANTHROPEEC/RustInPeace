//@ panic: attempt to add with overflow
fn main() {
    let plus = |n| n + 1;
    let n = 255u8;
    println!("{}", plus(n));
}
