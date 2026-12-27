//@ error: E0507
struct Record { body: String }
fn steal(r: &Record) -> String { r.body }
fn main() {}
