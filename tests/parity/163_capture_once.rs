//@ error: E0382
fn main() {
    let text = String::from("once");
    let run = || drop(text);
    run();
    run();
}
