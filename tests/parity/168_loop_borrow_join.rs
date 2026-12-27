//@ error: E0506
fn main() {
    let mut x = 1;
    let y = 0;
    let mut r = &y;
    for _i in 0..2 {
        r = &x;
    }
    x = 2;
    println!("{}", r);
}
