//@ error: E0027
struct Data { a: i32, b: i32 }
fn main() {
    let data = Data { a: 1, b: 2 };
    let Data { a } = data;
}
