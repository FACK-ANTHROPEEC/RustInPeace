//@ error: E0277
struct Item;
fn main() { let items = vec![Item; 2]; }
