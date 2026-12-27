//@ error: E0506
fn main() {
    let mut count = 1;
    let show = || println!("{count}");
    count = 2;
    show();
}
