//@ error: E0599
use std::io::Read;
mod inner {
    use std::io::Cursor;
    pub fn load() {
        let mut c = Cursor::new(b"ok");
        let mut text = String::new();
        c.read_to_string(&mut text).unwrap();
    }
}
fn main() { inner::load(); }
