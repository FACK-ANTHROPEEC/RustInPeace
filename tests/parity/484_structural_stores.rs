struct Pair { x: u16, y: u16 }

fn index(i: usize) -> usize {
    println!("index {i}");
    i
}

fn produce() -> (i32, i32) {
    println!("rhs");
    (10, 20)
}

fn main() {
    let mut a = [1, 2];
    (a[index(1)], a[index(0)]) = produce();
    let (mut l, mut r) = (String::from("A"), String::from("B"));
    (l, r) = (r, l);
    let x: u16;
    let y: u16;
    Pair { x, y } = Pair { x: 8, y: 12 };
    let p: u8;
    let q: u8;
    [p, .., q] = [5, 0, 7];
    println!("{a:?} {l} {r} {x} {y} {p} {q}");
}
