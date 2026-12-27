//@ release
fn main() {
    let max = !0u128;
    let min = (max / 2).wrapping_add(1) as i128;
    println!("{} {}", max.wrapping_mul(max), max.wrapping_add(1));
    println!("{} {}", min.wrapping_neg(), min.wrapping_sub(1));
    println!("{} {}", (!min) as i8, min as u128);
}
