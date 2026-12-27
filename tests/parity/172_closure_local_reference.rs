//@ error: E0515
fn main() {
    let f = |value: i32| { return &value; };
    println!("{}", f(3));
}
