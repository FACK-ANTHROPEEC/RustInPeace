mod small {
    use std::cmp::min as pick;
    pub fn value() -> i32 { pick(1, 3) }
}
mod large {
    use std::cmp::max as pick;
    pub fn value() -> i32 { pick(1, 3) }
}
fn main() { println!("{} {}", small::value(), large::value()); }
