//@ error: E0515
struct Data { n: i32 }
fn unsound<'a>() -> &'a i32 {
    let local = Data { n: 7 };
    &local.n
}
fn main() {}
