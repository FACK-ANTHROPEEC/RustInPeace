//@ error: E0282
fn number() -> i32 {
    let items = Vec::new();
    42
}
fn main() { println!("{}", number()); }
