//@ 
// slices are views: mutating through a slice changes the original Vec.
fn bump(xs: &mut [i64]) {
    for i in 0..xs.len() {
        xs[i] += 10;
    }
}
fn main() {
    let mut v = vec![1i64, 2, 3, 4, 5];
    let s = &mut v[1..4];
    s[0] = 20;
    println!("{}", s.len());
    println!("{:?}", v);
    bump(&mut v[1..4]);
    println!("{:?}", v);
    let (left, right) = v.split_at_mut(2);
    left[0] = 100;
    right[0] = 200;
    println!("{:?} {:?}", left, right);
    println!("{:?}", v);
}
