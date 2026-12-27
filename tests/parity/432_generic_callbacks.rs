fn apply<T, U, F: Fn(T) -> U>(x: T, f: F) -> U { f(x) }
fn transform<T, U>(x: T, f: fn(T) -> U) -> U { f(x) }

fn main() {
    let pair = apply(8u8, |x| Some((x, x as usize)));
    let result = transform(pair.unwrap(), |p| p.1 + 10);
    println!("{result}");
}
