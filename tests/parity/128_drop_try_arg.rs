struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn inspect(a: Trace, b: i32) -> i32 { a.0 + b }
fn read() -> Option<i32> { println!("read"); None }
fn run() -> Option<i32> {
    let _base = Trace(1);
    Some(inspect(Trace(2), read()?))
}
fn main() { println!("{:?}", run()); }
