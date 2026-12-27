//@ error: E0382
fn main() {
    let x = Some(String::from("hello"));
    let value = x.unwrap();
    println!("{} {:?}", value, x);
}
