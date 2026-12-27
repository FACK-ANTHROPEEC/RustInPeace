#[derive(Debug)]
enum Value<T> { Data { v: T }, Empty }

fn main() {
    let v = Value::<u8>::Data { v: 5 };
    println!("{v:?}");
}
