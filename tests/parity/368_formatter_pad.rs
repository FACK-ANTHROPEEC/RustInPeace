use std::fmt;
struct Label;

impl fmt::Display for Label {
    fn fmt(&self, f: &mut fmt::Formatter) -> fmt::Result {
        f.pad("café")
    }
}

fn main() {
    println!("<{:*>8}> <{:.3}>", Label, Label);
}
