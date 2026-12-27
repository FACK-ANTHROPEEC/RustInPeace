struct Point(i32, i32);
fn main() {
    let ((name, mut n), Point(x, y)) = ((String::from("data"), 4), Point(2, 3));
    let p = &mut n;
    *p += x + y;
    let (name, n) = (name, n * 2);
    println!("{} {}", name, n);
}
