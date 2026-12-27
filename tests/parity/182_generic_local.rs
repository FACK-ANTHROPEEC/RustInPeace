//@ error: E0109
fn main() {
    let x = 1;
    let _y = x::<u8>;
}
