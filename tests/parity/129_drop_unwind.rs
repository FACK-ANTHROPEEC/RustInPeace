//@ panic: test unwind
struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn run() {
    let _f = Trace(2);
    panic!("test unwind");
}
fn main() {
    let _guard = Trace(1);
    run();
}
