struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
struct Group { z: Trace, a: Trace }
impl Drop for Group {
    fn drop(&mut self) { println!("group"); }
}
fn main() {
    let _g = Group { a: Trace(2), z: Trace(1) };
    let _pair = (Trace(3), Trace(4));
    let _list = vec![Trace(5), Trace(6)];
    let _items = [Trace(7), Trace(8)];
}
