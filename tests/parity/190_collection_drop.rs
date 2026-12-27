use std::collections::BTreeMap;
struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let mut m = BTreeMap::<i32, Trace>::new();
    m.insert(0, Trace(1));
    m.insert(0, Trace(2));
    m.entry(0).or_insert(Trace(3));
    println!("before clear");
    m.clear();
    println!("after clear");
    let mut v = vec![Trace(4)];
    v.clear();
    v.push(Trace(5));
    println!("after push");
}
