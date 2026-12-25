//@ args:
//@ stdin:
// compile-time evaluation: const arithmetic, const fn, control flow, arrays.
const BASE: usize = 3;
const MASK: u8 = (0xF0u8 >> 4) | 0x01;
const WIDE: i64 = 1i64 << 40;
const NEG: i32 = -17 / 5;
const REM: i32 = -17 % 5;
const B: bool = BASE < 4 && BASE != 5;

const fn gcd(a: i32, b: i32) -> i32 {
    if b == 0 { a } else { gcd(b, a % b) }
}
const fn sum_to(n: i32) -> i32 {
    let mut acc = 0;
    let mut i = 1;
    while i <= n {
        acc += i;
        i += 1;
    }
    acc
}
const G: i32 = gcd(48, 18);
const S: i32 = sum_to(10);

fn main() {
    let arr: [u8; BASE] = [1, 2, 3];
    println!("{} {} {} {} {} {}", BASE, MASK, WIDE, NEG, REM, B);
    println!("{} {} {:?}", G, S, arr);
}
