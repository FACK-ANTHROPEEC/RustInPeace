// Slicing: v[1..3], &v[..], &s[1..3], open-ended and inclusive ranges.
// Slices are views into the original Vec (writes through them hit the source);
// `to_vec()` makes an owned copy. String indices count UTF-8 bytes.

fn main() {
    let v: Vec<i64> = vec![10, 20, 30, 40, 50];

    let mid = &v[1..4];
    println!("mid = {:?}", mid);
    let head = &v[..2];
    let tail = &v[3..];
    let all = &v[..];
    println!("head = {:?}, tail = {:?}, all = {:?}", head, tail, all);

    let incl = &v[1..=3];
    let first_only = &v[..=0];
    println!("incl = {:?}, first only = {:?}", incl, first_only);

    let plain: Vec<i64> = v[1..3].to_vec();
    println!("plain = {:?}", plain);

    let s = String::from("RustInPeace");
    let part = &s[4..6];
    let prefix = &s[..4];
    let suffix = &s[4..];
    println!("part = {}, prefix = {}, suffix = {}", part, prefix, suffix);

    // an owned copy cloned from a slice: mutating it leaves the original alone
    let mut copy: Vec<i64> = v[0..2].to_vec();
    copy.push(99);
    println!("v = {:?}, copy = {:?}", v, copy);

    // slices plug into iterators and for loops
    let middle_sum: i64 = v[1..4].iter().sum();
    println!("sum of middle = {}", middle_sum);
    for (i, x) in v[2..].iter().enumerate() {
        println!("{} -> {}", i, x);
    }

    let nums: Vec<i64> = vec![1, 2, 3];
    println!("nums[0] = {}", nums[0]);
    let mut w: Vec<i64> = vec![1, 2, 3];
    w[1] = 20;
    println!("w = {:?}", w);
}
