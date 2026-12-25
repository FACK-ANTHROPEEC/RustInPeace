//@ panic: byte index 1 is not a char boundary
// slicing a string inside a multi-byte scalar panics instead of producing invalid UTF-8
fn main() {
    let s = "é";
    let part = &s[0..1];
    println!("{}", part);
}
