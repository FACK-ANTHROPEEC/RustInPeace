fn add8(a: u8, b: u8) -> u8 { a + b }
fn sub8(a: u8, b: u8) -> u8 { a - b }
fn mul8(a: u8, b: u8) -> u8 { a * b }
fn shl16(a: u16, s: u32) -> u16 { a << s }
fn shr16(a: u16, s: u32) -> u16 { a >> s }
fn shl8(a: u8, s: u32) -> u8 { a << s }
fn neg8(a: i8) -> i8 { -a }
fn main() {
    let a: u8 = 200;
    let b: u8 = 55;
    println!("{} {} {} {} {}", add8(a, b), sub8(a, b), a / b, a % b, mul8(100, 2));
    let x: i8 = -100;
    let y: i8 = 7;
    println!("{} {} {} {}", x + y, x / y, x % y, neg8(x));
    let c: i64 = 9_000_000_000;
    let d: i64 = 7;
    println!("{} {} {}", c / d, c % d, c - d);
    let e: u32 = 0xDEAD_BEEF;
    println!("{}:{}:{}", e & 0xFFFF, e | 0x1, e ^ 0xFF);
    println!("{} {} {}", shl16(1, 4), shl16(1, 12), shr16(0xF0F0, 4));
    println!("{} {}", shl8(3, 7), shr16(0xFFF0, 8));
    let g: i16 = -16;
    println!("{} {} {} {}", g >> 2, g >> 1, !0u8, !0u16);
    println!("{} {}", !5i32, !0i64);
    println!("{} {}", 1u8 & 0, 0u8 | 0x7F);
    println!("{}", 255u8 ^ 0x0F);
}
