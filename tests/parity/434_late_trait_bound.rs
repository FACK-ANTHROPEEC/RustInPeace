//@ error: E0277
fn empty<T: Copy>() -> Vec<T> { Vec::new() }

fn main() {
    let mut items = empty();
    items.push(String::from("not Copy"));
}
