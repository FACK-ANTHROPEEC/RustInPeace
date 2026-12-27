struct Trace(i32);
impl Drop for Trace {
    fn drop(&mut self) { println!("drop {}", self.0); }
}

fn main() {
    let array = [Trace(1), Trace(2), Trace(3), Trace(4)];
    let [head, mid @ .., _] = array;
    drop(mid);
    drop(head);
    let mut slot = Some(Trace(5));
    let item = slot.insert(Trace(6));
    item.0 += 1;
    drop(slot);
    drop(Some(Trace(8)).xor(Some(Trace(9))));
    drop(Some(Trace(10)).or(Some(Trace(11))));
}
