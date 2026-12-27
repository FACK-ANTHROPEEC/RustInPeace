//@ error: E0506
fn first<'a, 'b>(left: &'a i32, _right: &'b i32) -> &'a i32 { left }
fn main() {
    let mut x = 4;
    let y = 3;
    let n = first(&x, &y);
    x = 1;
    println!("{}", n);
}
