mod convert {
    pub fn id<T>(value: T) -> T { value }
}
fn empty<T>() -> Vec<T> { Vec::new() }
fn pair<A, B>(a: A, b: B) -> (A, B) { (a, b) }
fn main() {
    let echo = convert::id::<i32>;
    let first = pair::<_, u8>("first", 12);
    let mut vec = empty::<u8>();
    vec.push(first.1);
    println!("{:?} {} {:?}", first, echo(3), convert::id::<Vec<u8>>(vec));
}
