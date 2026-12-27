//@ error: E0382
fn main() {
    let v = vec![1, 2, 3];
    let it = v.iter();
    let _count = it.count();
    let _next = it.count();
}
