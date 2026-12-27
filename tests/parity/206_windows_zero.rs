//@ panic: window size must be non-zero
fn main() {
    let v = vec![1, 2];
    println!("{}", v.windows(0).count());
}
