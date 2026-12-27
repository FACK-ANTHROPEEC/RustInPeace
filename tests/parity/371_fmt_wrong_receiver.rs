//@ error: E0053
struct Row;
impl std::fmt::Display for Row {
    fn fmt(&mut self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        f.write_str("wrong")
    }
}
fn main() {}
