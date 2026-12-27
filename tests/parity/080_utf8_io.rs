//@ stdin: 螃蟹🦀é\n
use std::io;
fn main() {
    let mut line = String::new();
    let n = io::stdin().read_line(&mut line).unwrap();
    print!("{}:{}", n, line);
    eprintln!("{} chars", line.chars().count());
}
