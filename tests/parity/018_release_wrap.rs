//@ release
fn add8(a: u8, b: u8) -> u8 { a + b }
fn sub8(a: u8, b: u8) -> u8 { a - b }
fn mul8(a: u8, b: u8) -> u8 { a * b }
fn neg8(a: i8) -> i8 { -a }
fn shl8(a: u8, s: u32) -> u8 { a << s }
fn main() {
    println!("{} {} {}", add8(255, 1), sub8(0, 1), mul8(200, 2));
    println!("{} {} {}", neg8(-128), shl8(1, 9), shl8(1, 8));
    let a: i16 = 32767;
    println!("{}", a.wrapping_add(1));
}
