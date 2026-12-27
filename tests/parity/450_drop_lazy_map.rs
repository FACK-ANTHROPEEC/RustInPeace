struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let items = vec![Trace(1), Trace(2), Trace(3)];
    let mapped = items.into_iter().map(|x| {
        println!("visit {}", x.0);
        x.0 * 2
    });
    for value in mapped.take(1) {
        println!("yield {}", value);
    }
    println!("done");
}
