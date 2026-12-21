// NLL-lite: a borrow ends at its last use, not at the end of the block.
fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(1);
    v.push(2);

    let r = &v;
    println!("first look: {:?}", r);
    let r2 = &v;
    println!("second look: {:?}", r2);
    v.push(3); // ok: both shared borrows are dead after their last use
    println!("v = {:?}", v);

    let s = String::from("hello");
    let sr = &s;
    println!("s = {}", sr);
    let owned = s; // ok: sr's borrow ended at the println above
    println!("owned = {}", owned);

    let mut x = 1;
    let xr = &x;
    println!("x = {}", xr);
    x = 2; // ok: the borrow of x ended
    println!("x = {}", x);
}
