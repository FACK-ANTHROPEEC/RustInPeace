//@ error: E0425
mod child { use std::cmp::max as pick; }
fn main() { println!("{}", pick(1, 3)); }
