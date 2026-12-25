//@ args:
//@ stdin:
#[derive(Debug)]
enum Shape { Dot, Line(i32), Rect(bool, bool) }
fn main() {
    let shapes = [Shape::Dot, Shape::Line(3), Shape::Rect(true, false), Shape::Rect(false, false)];
    for s in shapes {
        let tag = match s {
            Shape::Dot => "dot",
            Shape::Line(0) => "zero line",
            Shape::Line(_) => "line",
            Shape::Rect(true, _) => "left",
            Shape::Rect(false, true) => "right-top",
            Shape::Rect(false, false) => "right-bottom",
        };
        println!("{}", tag);
    }
    let pairs = [(true, 1), (false, 2)];
    for (a, b) in pairs {
        let r = match (a, b) {
            (true, _) => "t",
            (false, 1) => "f1",
            (false, _) => "f",
            _ => "never",
        };
        println!("{}", r);
    }
}
