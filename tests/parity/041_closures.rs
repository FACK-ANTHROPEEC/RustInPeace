//@ args:
//@ stdin:
// closures are values: move snapshots, Fn bounds, FnMut capture mutation.
fn apply<F: Fn(i64) -> i64>(f: F, x: i64) -> i64 { f(x) }
fn twice<F: Fn(i64) -> i64>(f: F, x: i64) -> i64 { f(f(x)) }
fn main() {
    let mut n = 1;
    let get = move || n;
    n = 100;
    println!("{} {}", get(), n);
    println!("{}", apply(|x| x * 3, 7));
    println!("{}", twice(|x| x + 2, 5));
    let mut count = 0;
    let mut inc = || { count += 1; count };
    println!("{} {} {}", inc(), inc(), count);
    let s = String::from("hello");
    let consume = move || s.len();
    println!("{}", consume());
    let mut v = vec![1i64, 2, 3];
    let mut push = |x: i64| { v.push(x); v.len() };
    println!("{} {:?}", push(4), v);
}
