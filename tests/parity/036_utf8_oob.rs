//@ panic: byte index 5 is out of bounds of `abc`
fn main() {
    let s = "abc";
    let part = &s[1..5];
    println!("{}", part);
}
