//@ error: E0499
fn main() {
    let mut slot = Some(1);
    let saved = slot.insert(3);
    slot.take();
    println!("{}", saved);
}
