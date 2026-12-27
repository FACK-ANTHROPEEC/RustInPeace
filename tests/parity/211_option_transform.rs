fn main() {
    let a = Some(3).filter(|n| *n > 2).map(|n| n * 2);
    let b = None::<i32>.map_or_else(|| 99, |n| n * 2);
    let pair = a.zip(Some("twice"));
    println!("{:?} {} {:?}", a, b, pair);
    let mut calls = 0;
    let r = Some(7).ok_or_else(|| { calls += 1; "absent" });
    println!("{:?} {}", r, calls);
    let flat = Some(Some(3)).flatten();
    println!("{:?} {}", flat, flat.is_some_and(|n| n == 3));
}
