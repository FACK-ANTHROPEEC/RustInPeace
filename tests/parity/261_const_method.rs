const fn step(n: u8) -> u8 { n.wrapping_add(1) }
static LO: u8 = step(u8::MAX);
const fn triangular(n: u32) -> u32 {
    if n <= 1 { n } else { n + triangular(n - 1) }
}
const HI: u32 = triangular(10);
fn main() { println!("{LO} {HI}"); }
