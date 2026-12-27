//@ error: E0502
fn main() {
    let mut text = String::from("doubling");
    text.push_str(&text);
}
