//@ panic: attempt to negate with overflow
fn neg8(a: i8) -> i8 { -a }
fn main() {
    println!("{}", neg8(-128));
}
