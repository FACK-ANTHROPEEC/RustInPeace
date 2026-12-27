//@ error: E0506
fn main() {
    let first = 1;
    let mut second = 2;
    let mut pair = (&first, &first);
    if first > 0 {
        pair.0 = &second;
    }
    second = 3;
    println!("{}", pair.0);
}
