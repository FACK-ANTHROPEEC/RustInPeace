// mini-std + `use`: std::cmp::max / min, Vec::from, and use declarations.
use std::cmp::max;
use std::cmp::min;

fn clamp(v: i64, lo: i64, hi: i64) -> i64 {
    min(max(v, lo), hi)
}

fn main() {
    println!("max(3, 7) = {}", max(3, 7));
    println!("min(3, 7) = {}", min(3, 7));
    println!("clamp(12, 0, 10) = {}", clamp(12, 0, 10));
    println!("clamp(-5, 0, 10) = {}", clamp(-5, 0, 10));

    let a: Vec<i64> = vec![4, 5, 6];
    let b: Vec<i64> = Vec::from(a);
    let mut c = b.clone();
    c.push(7);
    println!("b = {:?}, c = {:?}", b, c);
    println!("direct = {}", std::cmp::max(25, 15) as f64 / 10.0);
}
