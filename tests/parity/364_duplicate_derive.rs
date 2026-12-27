//@ error: E0119
#[derive(Clone, Clone)]
struct Counter(i32);
fn main() {}
