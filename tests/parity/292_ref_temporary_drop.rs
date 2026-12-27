struct Item(i32);

impl Drop for Item {
    fn drop(&mut self) { println!("drop {}", self.0); }
}

fn main() {
    let ref x = Item(7);
    println!("read {}", x.0);
    println!("end");
}
