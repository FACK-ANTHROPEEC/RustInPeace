#[derive(Debug, Clone, Copy, PartialEq)]
struct Unit;
struct Point { x: i32, y: i32 }
fn main() {
    let marker = Unit;
    match marker { Unit => println!("{:?} {}", marker, marker == Unit) }
    let points = vec![Point { x: 1, y: 2 }, Point { x: 3, y: 4 }];
    println!("{}", points.iter().map(|Point { x, y }| x + y).sum::<i32>());
    for Point { x, y: height } in points {
        println!("{} {}", x, height);
    }
}
