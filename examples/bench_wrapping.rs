//@ release
// Signed output of a wrapping 32-bit counter.
fn main() {
    let mut counter = 1u32;
    let mut i = 0u32;
    while i < 1_000_000 {
        counter = counter.wrapping_mul(3).wrapping_add(i);
        i += 1;
    }
    println!("{}", counter as i32);
}
