#[derive(Copy, Clone, Debug, PartialEq)]
struct Point {
    x: i64,
    y: i64,
}

#[derive(Copy, Clone, Debug, PartialEq)]
enum Dir {
    Up,
    Right,
    Left(i64),
}

fn bump(mut p: Point) -> Point {
    p.x = p.x + 1;
    p.y = p.y + 1;
    p
}

fn label(d: Dir) -> String {
    match d {
        Dir::Up => String::from("up"),
        Dir::Right => String::from("right"),
        Dir::Left(n) => format!("left {}", n),
    }
}

fn main() {
    let a = Point { x: 1, y: 2 };
    let mut b = a;
    b.x = 10;
    println!("a = {:?}, b = {:?}", a, b);
    println!("a == Point(1,2): {}", a == Point { x: 1, y: 2 });

    // Copy: `a` is still usable after binding it to `b`.
    let c = bump(a);
    println!("after bump a = {:?}, c = {:?}", a, c);

    let p = Point { x: 3, y: 4 };
    let q = p;
    println!("p.x = {}, q.x = {}", p.x, q.x);

    let mut d = Dir::Up;
    let d2 = d;
    d = Dir::Left(5);
    println!("d = {:?}, d2 = {:?}, label(d2) = {}", d, d2, label(d2));

    let arr = [Point { x: 7, y: 8 }; 2];
    println!("arr = {:?}", arr);

    let mut pts = [Point { x: 1, y: 1 }, Point { x: 2, y: 2 }];
    let first = pts[0];
    pts[0].x = 100;
    println!("first = {:?}, pts[0] = {:?}", first, pts[0]);

    let mut total = 0;
    for pt in pts {
        total = total + pt.x;
    }
    println!("total = {}", total);
}
