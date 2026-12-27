struct Pair { a: String, b: String }
fn main() {
    let mut pair = Pair { a: String::from("hi"), b: String::from("world") };
    let a = &mut pair.a;
    let b = &mut pair.b;
    a.push_str("!");
    b.push_str("!");
    let title = pair.a;
    println!("{} {}", title, pair.b);
    pair.a = String::from("again");
    let same = pair;
    println!("{} {}", same.a, same.b);
}
