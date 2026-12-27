//@ error: E0382
fn main() {
    let mut i = 0;
    let a = &mut i;
    let b = a;
    *b += 2;
    *a += 1;
}
