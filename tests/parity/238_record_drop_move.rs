//@ error: E0509
struct Item { text: String, count: i32 }
impl Drop for Item { fn drop(&mut self) {} }
fn main() {
    let item = Item { text: String::from("x"), count: 2 };
    let Item { text, .. } = item;
}
