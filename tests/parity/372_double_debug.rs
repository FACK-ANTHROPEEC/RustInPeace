//@ error: E0119
#[derive(Debug)]
struct Point;

impl std::fmt::Debug for Point {
    fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        f.write_str("point")
    }
}
fn main() {}
