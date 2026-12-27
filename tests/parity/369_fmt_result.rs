use std::fmt::{self, Write};
fn greeting(out: &mut String, name: &str) -> fmt::Result {
    write!(out, "Hello, ")?;
    writeln!(out, "{name}!")
}
fn main() {
    let mut out = String::new();
    greeting(&mut out, "Rust").unwrap();
    print!("{out}");
}
