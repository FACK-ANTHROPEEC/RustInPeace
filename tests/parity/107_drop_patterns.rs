struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let pair = (Trace(1), Trace(2));
    let (x, y) = pair;
    let value = Some(Trace(3));
    if let Some(z) = value { println!("{}", z.0); }
    let v = Some(Trace(4));
    match v {
        Some(t) => { println!("{}", t.0); },
        None => {},
    }
    println!("{} {}", x.0, y.0);
}
