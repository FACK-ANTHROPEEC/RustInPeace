//@ stdin: alpha\r\n\r\nβeta\nlast\r
use std::io::{self, BufRead, BufReader};

fn main() -> io::Result<()> {
    let input = BufReader::new(io::stdin());
    for (i, line) in input.lines().enumerate() {
        println!("{} {:?}", i + 1, line?);
    }
    Ok(())
}
