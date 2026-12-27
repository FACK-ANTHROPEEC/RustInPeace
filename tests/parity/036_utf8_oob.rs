//@ panic: end byte index 5 is out of bounds for string of length 3
fn main() {
    let s = "abc";
    let part = &s[1..5];
    println!("{}", part);
}
