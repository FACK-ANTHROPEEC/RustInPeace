struct Data { a: i32, b: i32 }
fn main() {
    let mut data = Data { a: 1, b: 2 };
    let Data { ref mut a, .. } = data;
    *a += 4;
    data.b += *a;
    let Data { a, b } = &mut data;
    *a += *b;
    println!("{} {}", data.a, data.b);
}
