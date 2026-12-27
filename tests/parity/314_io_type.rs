//@ error: E0308
fn main() {
    let text = String::new();
    let _ = std::io::stdin().read_line(&text);
}
