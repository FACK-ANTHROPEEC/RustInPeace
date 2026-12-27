//@ error: E0119
#[derive(Clone)]
struct Item;
impl Clone for Item {
    fn clone(&self) -> Self { Item }
}
fn main() {}
