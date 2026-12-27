//@ error: E0506
fn main() {
    let mut x = 1;
    let view = &x;
    {
        let mut view = &x;
        let y = 3;
        view = &y;
        println!("{}", view);
    }
    x = 5;
    println!("{}", view);
}
