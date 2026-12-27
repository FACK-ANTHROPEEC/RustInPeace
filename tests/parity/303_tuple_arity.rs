type One<T> = (T,);
fn wrap<T>(x: T) -> One<T> { (x,) }

fn main() {
    let a: One<u8> = wrap(5);
    let (n,) = a;
    println!("{a:?} {n}");
}
