//@ error: E0308
fn main() { let n = 3; let &k = n; println!("{k}"); }
