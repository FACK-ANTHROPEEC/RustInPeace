fn apply<T, U>(input: T, f: fn(T) -> U) -> U { f(input) }
fn convert(x: u8) -> (bool, usize) { (x > 10, x as usize) }

fn main() {
    let out = apply(42u8, convert);
    println!("{} {}", out.0, out.1);
}
