struct Point<T> { x: T, y: T }
type Coord = Point<i32>;

fn main() {
    let p = Coord { x: 3, y: 4 };
    let Coord { x, y } = p;
    println!("{}", x * x + y * y);
}
