//@ error: E0506
fn main() {
    let mut data = Some(3);
    if let Some(ref n) = data {
        data = None;
        println!("{n}");
    }
}
