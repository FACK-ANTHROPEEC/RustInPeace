fn main() {
    let a: u8 = 250;
    println!("{} {}", a.wrapping_add(10), a.saturating_add(10));
    let b: i8 = -100;
    println!("{} {}", b.saturating_sub(50), b.wrapping_sub(100));
    println!("{}", 20u8.wrapping_mul(20));
    println!("{}", 20u8.saturating_mul(20));
}
