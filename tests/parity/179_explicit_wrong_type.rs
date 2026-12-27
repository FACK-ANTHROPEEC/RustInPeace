//@ error: E0308
fn id<T>(x: T) -> T { x }
fn main() { let _n = id::<bool>(4); }
