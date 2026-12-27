//@ error: E0308
fn accept<T>(items: Option<[T; 2]>) { drop(items); }
fn main() { accept(Some([1u8, 2, 3])); }
