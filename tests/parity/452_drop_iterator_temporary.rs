struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let xs = vec![Trace(1), Trace(2), Trace(3)];
    let found = xs.into_iter().find(|x| x.0 == 2).unwrap();
    println!("found {}", found.0);
    let ys = vec![Trace(4), Trace(5), Trace(6)];
    println!("nth {}", ys.into_iter().nth(1).unwrap().0);
    println!("after");
}
