use std::mem::take;

fn main() {
    let mut s = String::from("hello");
    let old = take(&mut s);
    let mut nums = vec![1, 2];
    println!("{old} {s:?} {:?}", take(&mut nums));
    println!("{nums:?}");
}
