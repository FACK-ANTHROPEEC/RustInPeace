//@ error: E0597
fn main() {
    let r;
    {
        let local = 5;
        r = &local;
    }
    println!("{}", r);
}
