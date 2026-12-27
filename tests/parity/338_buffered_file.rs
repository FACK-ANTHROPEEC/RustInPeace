use std::io::{BufRead, BufReader};
use std::fs::{self, File};

fn main() -> std::io::Result<()> {
    fs::write("data.txt", "line 1\nline 2\n")?;
    let f = File::open("data.txt")?;
    let reader = BufReader::new(f);
    for line in reader.lines() {
        println!("{}", line?);
    }
    Ok(())
}
