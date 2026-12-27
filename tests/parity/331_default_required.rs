//@ error: E0277
struct NoDefault;

#[derive(Default)]
struct Wrapper { inner: NoDefault }

fn main() {}
