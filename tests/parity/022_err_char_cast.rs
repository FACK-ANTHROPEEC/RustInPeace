//@ error: E0604
fn main() {
    let v: u32 = 65;
    let c = v as char;
    println!("{}", c);
}
