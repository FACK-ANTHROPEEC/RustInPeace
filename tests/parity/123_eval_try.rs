fn tap() -> i32 { println!("first"); 7 }
fn lookup() -> Option<i32> { println!("second"); None }
fn add(a: i32, b: i32) -> i32 { a + b }
fn run() -> Option<i32> { Some(add(tap(), lookup()?)) }
fn main() { println!("{:?}", run()); }
