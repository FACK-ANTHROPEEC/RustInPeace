//@ error: E0502
use std::path::PathBuf;
fn main() {
    let mut p = PathBuf::from("root");
    let file = p.file_name();
    p.push("new");
    println!("{file:?}");
}
