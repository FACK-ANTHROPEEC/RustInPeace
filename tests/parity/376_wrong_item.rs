//@ error: E0271
struct Items;
impl IntoIterator for Items {
    type Item = i32;
    type IntoIter = std::vec::IntoIter<u8>;
    fn into_iter(self) -> Self::IntoIter { vec![1u8].into_iter() }
}
fn main() {}
