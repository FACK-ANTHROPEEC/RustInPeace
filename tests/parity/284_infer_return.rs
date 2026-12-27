fn empty() -> Vec<i32> {
    let values = Vec::new();
    values
}

fn absent() -> Option<u8> {
    let value = None;
    value
}

fn main() { println!("{:?} {:?}", empty(), absent()); }
