//@ error: E0572
const CODE: i32 = if true { 1 } else { return 2 };

fn main() { println!("{CODE}"); }
