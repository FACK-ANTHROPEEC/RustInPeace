//@ error: E0503
fn main() {
    let mut x = 1;
    let mut increment = || x += 1;
    increment();
    x += 1;
    increment();
}
