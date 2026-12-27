//@ error: E0506
fn main() {
    let mut n = 1;
    let get = || &n;
    let value = get();
    n = 2;
    println!("{}", value);
}
