struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn pass(first: Trace, second: Trace) -> Trace {
    let _local = Trace(3);
    println!("pass {}", first.0);
    second
}
fn main() {
    let a = Trace(1);
    let b = Trace(2);
    let c = pass(a, b);
    let c = c;
    drop(&c);
    println!("back {}", c.0);
}
