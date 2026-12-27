//@ error: E0716
fn make() -> String { String::from("abc") }
fn main() {
    let r = make().as_str();
    println!("{}", r);
}
