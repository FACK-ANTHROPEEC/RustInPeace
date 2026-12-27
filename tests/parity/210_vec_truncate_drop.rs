struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let mut v = vec![Trace(1), Trace(2), Trace(3)];
    v.truncate(2);
    println!("short");
    let removed = v.remove(0);
    println!("removed {}", removed.0);
    v.clear();
    println!("empty");
}
