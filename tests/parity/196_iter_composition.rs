fn main() {
    let z: Vec<_> = (0..3).zip([2, 4, 6]).collect();
    let c: Vec<_> = (0..3).chain(vec![4, 6]).collect();
    let r: Vec<_> = (0..3).cycle().take(7).collect();
    println!("{:?} {:?} {:?}", z, c, r);
}
