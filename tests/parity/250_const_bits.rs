const MASK: u8 = !3u8;
const WRAP: u8 = 255u8.wrapping_add(2);
const SAT: i8 = 64i8.saturating_mul(3);
const POW: i16 = 5i16.pow(4);
const SIGN: i8 = 0xffu8 as i8;
const MAX: u128 = u128::MAX;

fn main() {
    println!("{MASK:#x} {WRAP} {SAT} {POW} {SIGN} {MAX}");
}
