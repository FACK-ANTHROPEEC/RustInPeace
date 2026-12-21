// enums, payloads, and an exhaustive match as the function's tail expression.
enum Shape {
    Circle(f64),
    Rect(f64, f64),
    Empty,
}

fn area(s: Shape) -> f64 {
    match s {
        Shape::Circle(r) => 3.14159 * r * r,
        Shape::Rect(w, h) => w * h,
        Shape::Empty => 0.0,
    }
}

fn main() {
    let shapes = vec![
        Shape::Circle(1.0),
        Shape::Rect(3.0, 4.0),
        Shape::Empty,
    ];
    for s in shapes {
        println!("area = {:.2}", area(s));
    }
}
