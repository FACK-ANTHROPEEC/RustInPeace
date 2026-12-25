//@ error: E0616
// reading a private struct field from outside its module.
mod m {
    pub struct P { x: i64 }
    impl P {
        pub fn new(x: i64) -> P { P { x } }
    }
}
fn main() {
    let p = m::P::new(5);
    println!("{}", p.x);
}
