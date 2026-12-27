use std::fmt::{self, Display, Formatter};

#[derive(Debug)]
struct Span { start: u8, end: u8 }

impl Display for Span {
    fn fmt(&self, f: &mut Formatter<'_>) -> fmt::Result {
        if f.alternate() { f.write_str("span: ")?; }
        write!(f, "{}..{}", self.start, self.end)
    }
}

fn main() {
    let span = Span { start: 3, end: 7 };
    println!("{span} {span:#} {span:?}");
    println!("{}", span.to_string());
}
