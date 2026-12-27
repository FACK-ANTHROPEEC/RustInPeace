struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
struct Wrap<T> { data: T }
enum Slot { Empty, Value(Trace) }
fn main() {
    let root = Trace(0);
    let _pair = (&root, Trace(1));
    let _nested = Wrap { data: Some(Box::new(Trace(2))) };
    let _item = Slot::Value(Trace(3));
    let _ = Trace(4);
    let _ = root;
    println!("done {}", root.0);
}
