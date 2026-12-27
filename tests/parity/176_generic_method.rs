struct Wrapper<T>(T);
impl<T> Wrapper<T> {
    fn new(value: T) -> Self { Self(value) }
    fn pair<U>(self, other: U) -> (T, U) { (self.0, other) }
    fn build<U>(value: T, other: U) -> (Self, U) { (Self(value), other) }
}
fn main() {
    let w = Wrapper::<i32>::new(7);
    let (a, b) = Wrapper::<i32>::build::<bool>(8, true);
    println!("{:?} {} {}", w.pair::<&str>("v"), a.0, b);
}
