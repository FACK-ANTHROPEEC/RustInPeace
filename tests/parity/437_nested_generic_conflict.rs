//@ error: E0308
fn check<T>(x: Option<(T, [T; 2])>) { drop(x); }
fn main() { check(Some((true, [1u8, 2]))); }
