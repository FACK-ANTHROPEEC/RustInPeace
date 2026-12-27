//@ error: E0277
trait Produce {
    type Item;
    fn get(&self) -> Self::Item;
}
struct Pack<T>(T);
impl<T: Copy> Produce for Pack<T> {
    type Item = T;
    fn get(&self) -> T { self.0 }
}
fn read<P: Produce>(p: &P) -> P::Item { p.get() }

fn main() {
    let _ = read(&Pack(String::from("not Copy")));
}
