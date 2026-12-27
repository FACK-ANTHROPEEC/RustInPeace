use std::io::{BufRead, Read};
fn main() {
    let original = &b"a\nb\n"[..];
    let mut input = original;
    let mut text = String::new();
    input.read_line(&mut text).unwrap();
    println!("{text:?} {input:?} {original:?}");
    input.read_to_string(&mut text).unwrap();
    println!("{text:?} {input:?} {original:?}");
}
