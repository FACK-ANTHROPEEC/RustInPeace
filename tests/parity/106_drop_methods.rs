struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
struct Wrapper { item: Trace, other: Trace }
impl Wrapper {
    fn into_item(self) -> Trace { self.item }
}
fn main() {
    let outer = Wrapper { item: Trace(8), other: Trace(9) };
    let inner = outer.into_item();
    println!("{}", inner.0);
}
