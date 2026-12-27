struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let items = vec![Trace(1), Trace(2), Trace(3), Trace(4)];
    for x in items.into_iter().map(|t| {
        println!("visit {}", t.0);
        t
    }).take(2).rev() {
        println!("got {}", x.0);
        break;
    }
    println!("after");
}
