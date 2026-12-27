struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
struct Pair { left: Trace, right: Trace }
fn main() {
    let mut pair = Pair { left: Trace(1), right: Trace(2) };
    let first = pair.left;
    pair.left = Trace(3);
    pair.right = Trace(4);
    println!("first {}", first.0);
    let mut t = (Trace(5), Trace(6));
    let moved = t.0;
    t.0 = Trace(7);
    drop(moved);
}
