//@ error: E0508
fn main() {
    let arr = [String::from("one"), String::from("two")];
    let _item = arr[1];
}
