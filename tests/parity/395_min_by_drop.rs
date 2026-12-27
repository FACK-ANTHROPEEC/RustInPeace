struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let xs = vec![Trace(2), Trace(3), Trace(1)];
    let best = xs.into_iter().min_by(|a, b| a.0.cmp(&b.0)).unwrap();
    println!("best {}", best.0);
}
