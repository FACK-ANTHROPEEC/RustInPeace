struct Data { a: String, b: String }
fn main() {
    let data = Data { a: String::from("one"), b: String::from("two") };
    let next = Data { a: String::from("new"), ..data };
    println!("{} {} {}", data.a, next.a, next.b);
}
