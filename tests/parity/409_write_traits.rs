use std::fmt::Write as _;
use std::io::Write as _;

fn main() {
    let mut s = String::new();
    write!(s, "hi").unwrap();
    let mut v: Vec<u8> = vec![];
    writeln!(v, "{s}").unwrap();
    println!("{v:?}");
}
