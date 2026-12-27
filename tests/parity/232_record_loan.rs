//@ error: E0506
struct Data { a: i32, b: i32 }
fn main() {
    let mut data = Data { a: 1, b: 2 };
    let Data { ref a, .. } = data;
    data.a += 3;
    println!("{}", a);
}
