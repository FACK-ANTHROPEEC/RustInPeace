#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
enum Cursor {
    Start,
    At(u32, u32),
    Past(u32),
}

impl Cursor {
    fn reset(&mut self) -> Cursor {
        std::mem::replace(&mut *self, Cursor::Start)
    }
}

fn main() {
    let mut cur = Cursor::At(2, 7);
    let alias = &mut cur;
    let old = alias.reset();
    println!("{:?} {:?}", old, alias);
    *alias = Cursor::Past(9);
    let snapshot = *alias;
    *alias = Cursor::At(3, 1);
    println!("{:?} {:?} {}", snapshot, cur, old < cur);
}
