struct Batch<T> { values: Vec<T> }
impl<T> IntoIterator for Batch<T> {
    type Item = T;
    type IntoIter = std::vec::IntoIter<T>;
    fn into_iter(self) -> Self::IntoIter { self.values.into_iter() }
}

fn main() {
    for n in (Batch { values: vec![1, 2] }) { println!("{n}"); }
    let batches = vec![Batch { values: vec![3, 4] }, Batch { values: vec![5] }];
    let all: Vec<_> = batches.into_iter().flatten().collect();
    println!("{all:?}");
}
