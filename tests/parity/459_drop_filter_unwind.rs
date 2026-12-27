//@ panic: filter halted
struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let xs = vec![Trace(1), Trace(2), Trace(3)];
    let _ = xs.into_iter().filter(|x| {
        if x.0 == 2 { panic!("filter halted"); }
        true
    }).count();
}
