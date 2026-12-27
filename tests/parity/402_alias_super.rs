use std::cmp::max as pick;
mod child {
    use super::pick;
    pub fn value() -> i32 { pick(2, 3) }
}
fn main() { println!("{}", child::value()); }
