//@ error: E0403
struct Wrapper<T>(T);
impl<T> Wrapper<T> {
    fn pair<T>(&self, x: T) {}
}
fn main() {}
