//@ error: E0499
fn main() {
    let mut it = vec![1, 2].into_iter();
    let taken = it.by_ref();
    let _ = it.next();
    println!("{}", taken.count());
}
