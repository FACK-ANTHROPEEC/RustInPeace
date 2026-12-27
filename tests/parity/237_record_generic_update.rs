//@ error: E0308
struct Record<T> { value: T, count: i32 }
fn main() {
    let r = Record { value: "hello", count: 1 };
    let _other = Record { value: 4, ..r };
}
