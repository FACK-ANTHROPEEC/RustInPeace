struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let it = std::iter::once(Trace(1)).chain(vec![Trace(2), Trace(3)])
        .inspect(|x| println!("unexpected {}", x.0));
    println!("length {}", it.take(0).count());
}
