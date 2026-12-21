// structs, inherent impls, &self, &mut self, and a Debug print that looks
// suspiciously like #[derive(Debug)].
struct Point {
    x: i64,
    y: i64,
}

impl Point {
    fn new(x: i64, y: i64) -> Point {
        Point { x: x, y: y }
    }

    fn norm2(&self) -> i64 {
        self.x * self.x + self.y * self.y
    }

    fn translate(&mut self, dx: i64, dy: i64) {
        self.x = self.x + dx;
        self.y = self.y + dy;
    }
}

fn main() {
    let mut p = Point::new(3, 4);
    println!("p = {:?}", p);
    println!("norm2 = {}", p.norm2());
    p.translate(1, 1);
    println!("after translate: {:?}", p);

    let q = Point { x: 10, y: 20 };
    println!("q.x + q.y = {}", q.x + q.y);
    println!("q = {:?}", q);
}
