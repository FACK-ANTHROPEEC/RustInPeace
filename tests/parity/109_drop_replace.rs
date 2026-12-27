struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let a = Trace(1);
    let b = Trace(2);
    let mut value = Some(a);
    value = Some(b);
    println!("done");
}
