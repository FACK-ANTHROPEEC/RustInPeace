// This one does not compile. That is the whole point.
fn main() {
    let s = String::from("hello");
    let t = s;              // `s` is moved here
    println!("{}", s);      // error[E0382]: use of moved value: `s`
    println!("{}", t);
}
