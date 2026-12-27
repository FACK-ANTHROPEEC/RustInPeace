struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let mut it = vec![Trace(1), Trace(2), Trace(3), Trace(4)].into_iter()
        .filter(|x| x.0 != 1);
    let keep: Vec<_> = it.by_ref().take(1).collect();
    let next = it.next().unwrap();
    println!("keep {} next {}", keep[0].0, next.0);
    drop(it);
    println!("after");
}
