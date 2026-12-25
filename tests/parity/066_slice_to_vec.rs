//@ args:
//@ stdin:
// slices are views (writes reach the source); to_vec() makes an owned copy.
fn main() {
    let mut v: Vec<i64> = vec![1, 2, 3, 4, 5];
    let mut w = v[1..4].to_vec();
    w.push(99);
    w[0] = -7;
    println!("{:?} {:?}", v, w);
    {
        let view = &mut v[1..4];
        view[0] = 20;
        view[2] = 40;
    }
    println!("{:?}", v);
    let part: Vec<i64> = v[2..].to_vec();
    let tail: Vec<i64> = v[..2].to_vec();
    println!("{:?} {} {:?} {}", part, part.len(), tail, tail.len());
}
