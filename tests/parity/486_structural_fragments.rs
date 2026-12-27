macro_rules! apply {
    ($op:expr, $($x:expr),+) => { ($op)($($x),+) };
}
macro_rules! product {
    ($($n:expr),+) => { 1 $( * $n )+ };
}
macro_rules! select {
    (3) => { 100 };
    ($n:expr) => { 8 - $n };
}
macro_rules! forward {
    ($n:expr) => { select!($n) };
}
fn main() {
    let n = apply!(|x: i32, y: i32| x + y, 3, 5);
    println!("{} {} {} {}", product!(1+2, n-1, 6/3), select!(3), forward!(3), forward!(1 + 4));
}
