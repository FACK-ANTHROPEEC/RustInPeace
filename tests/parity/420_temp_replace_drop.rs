struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("d{}", self.0); }
}
fn main() {
    let old = Some(Trace(3)).replace(Trace(4));
    println!("before");
    drop(old);
    let empty = None.replace(Trace(5));
    drop(empty);
    println!("end");
}
