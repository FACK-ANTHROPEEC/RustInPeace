//@ error: E0277
struct Items;

impl IntoIterator for Items {
    type Item = i32;
    type IntoIter = i32;
    fn into_iter(self) -> i32 { 1 }
}
fn main() {}
