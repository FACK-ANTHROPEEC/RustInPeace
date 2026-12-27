//@ error: E0382
fn main() {
    let text = String::from("mine");
    let show = move || println!("{text}");
    println!("{}", text);
    show();
}
