//@ error: E0382
fn run(flag: bool) {
    let s = String::from("a");
    let t = if flag { s } else { String::from("b") };
    println!("{} {}", t, s);
}
fn main() { run(true); }
