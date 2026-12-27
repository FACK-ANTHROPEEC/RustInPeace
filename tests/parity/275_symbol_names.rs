struct Item { a: i32 }
fn Item() -> i32 { 42 }
fn ignore(_: i32, _: bool) {}

fn main() {
    ignore(1, true);
    let item = Item { a: Item() };
    println!("{}", item.a);
}
