use std::fs::File;
use std::io::{Read, Write};

fn main() -> std::io::Result<()> {
    let mut out = File::create("data.txt")?;
    out.write_all(b"hi ")?;
    writeln!(out, "{}", 42)?;
    drop(out);
    let mut s = String::new();
    let count = File::open("data.txt")?.read_to_string(&mut s)?;
    println!("{count} {s:?}");
    Ok(())
}
