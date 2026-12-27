//@ error: E0596
fn main() {
    let data = Some(3);
    let Some(ref mut n) = data else { return; };
    *n = 7;
}
