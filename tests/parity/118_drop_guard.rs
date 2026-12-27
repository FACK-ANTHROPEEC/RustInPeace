struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let entry = Some(Trace(2));
    match entry {
        Some(t) if t.0 == 1 => { println!("first"); },
        Some(t) => { println!("second {}", t.0); },
        None => {},
    }
    let tuple = (Trace(3), Trace(4));
    let (a, _) = tuple;
    drop(a);
    println!("{}", tuple.1.0);
}
