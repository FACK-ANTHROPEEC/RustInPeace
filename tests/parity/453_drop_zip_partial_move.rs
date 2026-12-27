struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let a = vec![Trace(1), Trace(2), Trace(3)];
    let b = vec![Trace(4), Trace(5)];
    for (value, _) in a.into_iter().zip(b) {
        println!("got {}", value.0);
        break;
    }
    println!("after");
}
