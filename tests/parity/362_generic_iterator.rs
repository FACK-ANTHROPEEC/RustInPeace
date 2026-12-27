struct Single<T> { data: Option<T> }
impl<T> Iterator for Single<T> {
    type Item = T;
    fn next(&mut self) -> Option<T> { self.data.take() }
}

fn main() {
    let mut it = Single { data: Some(7u8) };
    let first: Option<u8> = it.next();
    println!("{first:?}");
    for n in (Single { data: Some(42) }) { println!("{n}"); }
}
