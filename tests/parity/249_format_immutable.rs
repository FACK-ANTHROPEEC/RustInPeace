//@ error: E0596
use std::fmt::Write;

fn main() {
    let s = String::new();
    write!(s, "message").unwrap();
}
