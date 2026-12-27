struct Code(u8);
impl std::fmt::Debug for Code {
    fn fmt(&self, f: &mut std::fmt::Formatter) -> std::fmt::Result {
        if f.alternate() { write!(f, "hex:{:02x}", self.0) }
        else { write!(f, "{:02x}", self.0) }
    }
}

fn main() {
    let values = vec![Code(1), Code(255)];
    println!("{values:?}");
    println!("{values:#?}");
}
