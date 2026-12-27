fn main() {
    let mut it = vec![1, 2, 3].into_iter();
    let prefix: Vec<_> = it.by_ref().take(2).collect();
    println!("{prefix:?} {:?}", it.next());
}
