//@ error: E0320
struct Chain<T> {
    value: T,
    next: Option<Box<Chain<Vec<T>>>>,
}

fn main() {
    let item = Chain { value: 1, next: None };
}
