#[derive(Clone)]
struct Trace(u8);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let empty = vec![Trace(1); 0];
    println!("len {}", empty.len());
    let mut values = vec![Trace(2); 3];
    values[0].0 = 3;
}
