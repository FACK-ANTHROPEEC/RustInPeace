//@ 
// NLL: a mutable borrow ends at its last use, allowing later access.
fn main() {
    let mut v = vec![1, 2, 3];
    let r = &mut v;
    r.push(4);
    println!("{}", r.len());
    v.push(5);
    let x = &v[0];
    println!("{}", x);
    v.push(6);
    println!("{:?}", v);
}
