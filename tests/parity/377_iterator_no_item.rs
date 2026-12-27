//@ error: E0046
struct Counter;
impl Iterator for Counter {
    fn next(&mut self) -> Option<usize> { None }
}
fn main() {}
