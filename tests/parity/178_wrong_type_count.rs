//@ error: E0107
fn id<T>(x: T) -> T { x }
fn main() { let _n = id::<u8, u16>(4); }
