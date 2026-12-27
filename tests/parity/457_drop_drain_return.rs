struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let mut v = vec![Trace(1), Trace(2), Trace(3), Trace(4)];
    for t in v.drain(1..3) {
        println!("got {}", t.0);
        return;
    }
}
