trait Produce {
    type Item;
    fn get(&self) -> Self::Item;
}
struct Pack<T>(T);
impl<T: Copy> Produce for Pack<T> {
    type Item = T;
    fn get(&self) -> Self::Item { self.0 }
}
fn extract<P: Produce>(value: &P) -> Option<P::Item> {
    Some(value.get())
}
fn main() {
    let x: Option<u8> = extract(&Pack(9u8));
    println!("{}", x.unwrap());
}
