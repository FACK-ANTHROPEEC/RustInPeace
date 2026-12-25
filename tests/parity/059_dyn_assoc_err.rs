//@ error: E0191
// an associated type must be specified for a trait object.
trait Store { type Item; fn get(&self) -> i64; }
fn main() {
    let _x: Option<Box<dyn Store>> = None;
}
