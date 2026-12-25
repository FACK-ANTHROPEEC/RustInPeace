//@ panic: attempt to shift left with overflow
fn shl8(a: u8, s: u32) -> u8 { a << s }
fn main() {
    println!("{}", shl8(1, 8));
}
