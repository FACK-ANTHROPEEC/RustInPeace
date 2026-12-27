//@ error: E0277
fn show<T>(value: T) { println!("{value:?}"); }
fn main() { show(13); }
