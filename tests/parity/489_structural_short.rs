//@ error: E0528
fn main() {
    let [left, .., right] = [1];
    println!("{} {}", left, right);
}
