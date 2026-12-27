//@ stdin: Rust🦀\n
use std::io::{self, Read};
fn main() {
    let mut bytes = Vec::new();
    let count: usize = io::stdin().read_to_end(&mut bytes).unwrap();
    println!("{count} {bytes:?}");
}
