//@ error: E0382
fn main() {
    let v = vec![2, 4];
    let _numbers = v.into_iter();
    println!("{}", v.len());
}
