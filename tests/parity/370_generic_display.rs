use std::fmt::{self, Display};

struct Pair<T>(T, T);
impl<T: Display> Display for Pair<T> {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        write!(f, "{}:{}", self.0, self.1)
    }
}
fn main() { println!("{}", Pair(1, 2)); }
