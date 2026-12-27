struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let mut i = 0;
    let result = loop {
        i += 1;
        let local = Trace(i);
        if i == 1 { continue; }
        let _another = Trace(i + 2);
        break local;
    };
    println!("after {}", result.0);
    let inner = { let temp = Trace(5); temp };
    println!("end {}", inner.0);
}
