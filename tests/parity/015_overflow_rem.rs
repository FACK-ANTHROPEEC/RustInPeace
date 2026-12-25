//@ panic: attempt to calculate the remainder with overflow
fn rem8(a: i8, b: i8) -> i8 { a % b }
fn main() {
    println!("{}", rem8(-128, -1));
}
