struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
struct Pair { a: Trace, b: Trace }
fn pair() -> Pair {
    println!("base");
    Pair { a: Trace(1), b: Trace(2) }
}
fn main() {
    let p = Pair { a: { println!("field"); Trace(3) }, ..pair() };
    println!("before pattern");
    let Pair { b, .. } = p;
    println!("{} {}", p.a.0, b.0);
}
