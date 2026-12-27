fn main() {
    let x: Option<i32> = None.take();
    println!("{x:?} {:?}", None.take().unwrap_or(3));
    println!("{}", None.get_or_insert_with(|| 42));
}
