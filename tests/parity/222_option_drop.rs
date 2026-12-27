struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}
fn main() {
    let owned = Some(Trace(1));
    let held = owned.unwrap_or(Trace(2));
    println!("holding {}", held.0);
    let mut option = Some(Trace(3));
    let previous = option.replace(Trace(4));
    drop(previous);
    println!("taking");
    drop(option.take());
    println!("end");
}
