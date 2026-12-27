#[derive(Debug, Clone, Copy)]
struct Wrapper<T>(T);

fn main() {
    let a = Wrapper(Wrapper(7));
    let b = a;
    println!("{a:?} {b:?}");
}
