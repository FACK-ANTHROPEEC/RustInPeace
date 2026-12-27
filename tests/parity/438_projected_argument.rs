trait Combine {
    type Item;
    fn combine(&self, a: Self::Item) -> Self::Item;
}
struct Offset(i32);
impl Combine for Offset {
    type Item = i32;
    fn combine(&self, a: i32) -> i32 { self.0 + a }
}
fn add<C: Combine>(c: &C, a: C::Item) -> C::Item { c.combine(a) }
fn main() { println!("{}", add(&Offset(3), 6)); }
