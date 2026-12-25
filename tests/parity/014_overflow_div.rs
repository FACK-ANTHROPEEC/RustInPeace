//@ panic: attempt to divide with overflow
fn div8(a: i8, b: i8) -> i8 { a / b }
fn main() {
    let x = div8(-128, -1);
    println!("{}", x);
}
