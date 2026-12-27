struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let items = vec![Trace(1), Trace(2), Trace(3)];
    for t in items {
        println!("visit {}", t.0);
        let _local = Trace(t.0 + 10);
        if t.0 == 2 { break; }
    }
    println!("after");
}
