//@ error: E0596
fn main() {
    let data = [1, 2];
    let it = data.iter();
    println!("{:?}", it.find(|&&n| n > 1));
}
