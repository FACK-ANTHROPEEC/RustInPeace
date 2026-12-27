//@ error: E0072
struct Wrapper<T>(T);
struct Loop(Wrapper<Loop>);
fn main() {}
