use std::fmt::{Display as Show, Formatter as Output, Result as Status};

struct Ticket(u32);
impl Show for Ticket {
    fn fmt(&self, out: &mut Output) -> Status {
        write!(out, "#{:04}", self.0)
    }
}
fn main() { println!("{}", Ticket(17)); }
