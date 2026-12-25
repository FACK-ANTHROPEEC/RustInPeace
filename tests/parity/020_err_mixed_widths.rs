//@ error: E0308
fn main() {
    let a: u8 = 1;
    let b: u32 = 2;
    let c = a + b;
    println!("{}", c);
}
