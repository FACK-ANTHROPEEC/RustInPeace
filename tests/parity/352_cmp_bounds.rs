use std::cmp::{min, max};
fn main() {
    println!("{}", max(true, false));
    println!("{:?}", min(Some(2), None));
    println!("{:?}", max((1, 3), (1, 2)));
}
