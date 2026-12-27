//@ error: E0004
use std::cmp::Ordering;

fn main() {
    match 1.cmp(&3) {
        Ordering::Less => {}
        Ordering::Equal => {}
    }
}
