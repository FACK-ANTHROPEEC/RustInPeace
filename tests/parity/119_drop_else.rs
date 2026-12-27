struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn run(x: Option<Trace>) {
    let _guard = Trace(1);
    let Some(item) = x else { println!("missing"); return; };
    println!("value {}", item.0);
}
fn main() {
    run(Some(Trace(2)));
    run(None);
}
