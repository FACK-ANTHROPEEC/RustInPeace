//@ error: E0308
fn main() {
    let Some(number) = Some(42) else { println!("missing"); };
    println!("{}", number);
}
