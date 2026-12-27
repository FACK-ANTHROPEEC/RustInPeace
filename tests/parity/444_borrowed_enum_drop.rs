struct Label(i32);

impl Drop for Label {
    fn drop(&mut self) {
        println!("drop {}", self.0);
    }
}

enum Slot {
    Empty,
    Full(Label),
}

fn access(slot: &mut Slot) -> &mut Slot {
    println!("access");
    slot
}

fn main() {
    let mut slot = Slot::Full(Label(7));
    if let Slot::Full(ref mut label) = *access(&mut slot) {
        label.0 += 1;
    }
    println!("clear");
    *access(&mut slot) = Slot::Empty;
    println!("reload");
    *access(&mut slot) = Slot::Full(Label(9));
}
