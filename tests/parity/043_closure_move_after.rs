//@ error: E0382
// `move` takes ownership of the captured String.
fn main() {
    let s = String::from("hi");
    let f = move || s.len();
    println!("{}", s);
    println!("{}", f());
}
