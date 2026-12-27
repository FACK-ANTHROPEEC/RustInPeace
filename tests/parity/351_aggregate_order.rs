fn main() {
    let mut a = [None, Some(2), Some(1), None];
    let mut b = vec![Err(3), Ok(9), Err(1), Ok(2)];
    a.sort();
    b.sort();
    println!("{a:?} {b:?}");
    println!("{:?}", b.into_iter().min());
}
