//@ error: E0038
// a trait returning Self by value is not dyn compatible.
trait Dup { fn dup(&self) -> Self; }
fn main() {
    let _x: Option<Box<dyn Dup>> = None;
}
