// #[derive(Debug, Clone, PartialEq)] on structs and enums, plus #[allow(...)].
// Debug is already the default `{:?}` formatting; PartialEq generates `__eq__`;
// Clone lets `.clone()` copy the value.

#[derive(Debug, Clone, PartialEq)]
struct Point {
    x: i64,
    y: i64,
}

#[allow(dead_code)]
#[derive(Debug, Clone, PartialEq)]
enum Shape {
    Circle(i64),
    Rect(i64, i64),
    Empty,
}

fn main() {
    let a = Point { x: 1, y: 2 };
    let b = Point { x: 1, y: 2 };
    let c = Point { x: 3, y: 4 };
    println!("a == b: {}", a == b);
    println!("a == c: {}", a == c);
    let d = a.clone();
    println!("d = {:?}", d);
    println!("a == d after clone: {}", a == d);

    let s1 = Shape::Circle(5);
    let s2 = Shape::Circle(5);
    let s3 = Shape::Rect(3, 4);
    let s4 = Shape::Empty;
    let s5 = Shape::Empty;
    println!("s1 == s2: {}", s1 == s2);
    println!("s1 == s3: {}", s1 == s3);
    println!("s4 == s5: {}", s4 == s5);
    let s6 = s3.clone();
    println!("s3 = {:?}, clone eq: {}", s3, s3 == s6);
}
