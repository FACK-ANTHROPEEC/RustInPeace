//@ stdin: a\r\n水🦀\nlast\r
use std::io::{self, Read};

fn main() -> io::Result<()> {
    let mut input = io::stdin();
    let mut data = String::new();
    let first: usize = input.read_line(&mut data)?;
    let rest: usize = input.read_to_string(&mut data)?;
    println!("{first} {rest} {data:?}");
    Ok(())
}
