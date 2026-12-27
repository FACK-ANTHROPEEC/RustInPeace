use std::io::{BufRead, Cursor};
fn main() {
    let data = Cursor::new(b"good\n\xff\nagain\r\n");
    for line in data.lines() {
        println!("{:?}", line.ok());
    }
}
