//@ error: E0506
fn main() {
    let mut n = 2;
    let r = &n;
    {
        let r = &5;
        println!("{}", r);
    }
    n = 3;
    println!("{}", r);
}
