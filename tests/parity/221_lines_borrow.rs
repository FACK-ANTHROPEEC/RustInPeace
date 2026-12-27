//@ error: E0502
fn main() {
    let mut s = String::from("one two");
    let words = s.split_whitespace();
    s.push_str(" three");
    println!("{}", words.count());
}
