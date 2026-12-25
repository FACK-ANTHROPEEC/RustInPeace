//@ error: E0382
// a closure that returns its captured String by value is FnOnce.
fn main() {
    let s = String::from("hi");
    let f = move || s;
    let a = f();
    let b = f();
    println!("{}{}", a, b);
}
