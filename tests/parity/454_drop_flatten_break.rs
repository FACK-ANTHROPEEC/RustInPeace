struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let groups = vec![vec![Trace(1), Trace(2)], vec![Trace(3), Trace(4)]];
    for t in groups.into_iter().flatten() {
        println!("got {}", t.0);
        break;
    }
    println!("after");
}
