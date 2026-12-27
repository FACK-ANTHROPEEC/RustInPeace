struct Point<T> { x: T, y: T }
impl<T> Point<T> {
    fn new(x: T, y: T) -> Self { Self { x, y } }
}
fn main() {
    let a = Point::<i32> { x: 1, y: 9 };
    let b = Point::<u8>::new(4, 7);
    println!("{} {}", a.x + a.y, b.x + b.y);
}
