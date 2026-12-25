fn main() {
    let a: u16 = 300;
    println!("{}", a as u8);
    let b: i32 = -1;
    println!("{}", b as u8);
    println!("{}", b as u32);
    let c: i8 = -128;
    println!("{} {} {}", c as i64, c as u8, c as u64);
    let d: i64 = 70000;
    println!("{}", d as u16);
    let f: f64 = 3.9;
    println!("{} {}", f as u8, (-3.9) as i32);
    let big: f64 = 1e30;
    println!("{}", big as u8);
    let nan = 0.0f64 / 0.0;
    println!("{} {}", (-1e30) as u8, nan as i32);
    println!("{}", 18446744073709551615u64 as i64);
    println!("{}", 65u8 as char);
    println!("{}", 'A' as u32);
    let v: u8 = 200;
    println!("{}", v as f64);
    let q: f64 = 16777217.0;
    println!("{}", q as f32);
    println!("{}", 1i32 as f32);
}
