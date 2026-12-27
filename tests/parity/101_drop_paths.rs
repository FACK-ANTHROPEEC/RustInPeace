struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn parse(flag: bool) -> Option<i32> {
    let _guard = Trace(1);
    let value = if flag { Some(7) } else { None };
    let n = value?;
    let _guard = Trace(2);
    if n == 7 { return Some(n); }
    let _later = Trace(3);
    None
}
fn main() {
    println!("{:?}", parse(false));
    println!("{:?}", parse(true));
}
