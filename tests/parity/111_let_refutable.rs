//@ error: E0005
fn main() {
    let Some(number) = Some(42);
    println!("{}", number);
}
