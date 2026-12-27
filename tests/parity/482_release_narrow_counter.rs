//@ release
fn main() {
    let mut counter = 1u16;
    let mut i = 0u16;
    while i < 1000 {
        counter = counter.wrapping_mul(3).wrapping_add(i);
        i += 1;
    }
    let signed = counter as i16;
    println!("{} {} {}", counter, !signed, signed as i32);
}
