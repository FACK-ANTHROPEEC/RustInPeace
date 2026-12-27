//@ error: E0282
fn main() {
    let mut x = Some(2);
    let p = x.get_or_insert(5);
    None.take();
    println!("{}", p);
}
