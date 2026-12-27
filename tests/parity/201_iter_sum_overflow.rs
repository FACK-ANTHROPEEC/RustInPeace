//@ panic: attempt to add with overflow
fn main() {
    let data: Vec<u8> = vec![250, 6];
    let total: u8 = data.into_iter().sum();
    println!("{}", total);
}
