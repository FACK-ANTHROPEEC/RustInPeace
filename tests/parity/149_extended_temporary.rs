fn make() -> String { String::from("example") }
fn view(s: &str) -> &str { s }
fn main() {
    let r = &make();
    let saved = view(r);
    println!("{} {}", saved, saved.len());
}
