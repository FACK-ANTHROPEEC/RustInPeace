//@ error: E0382
fn main() {
    let data = (String::from("left"), String::from("right"));
    let (first, _) = data;
    println!("{}", data.1);
    println!("{} {:?}", first, data);
}
