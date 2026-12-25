//@ error: E0624
// calling a private inherent method from another module.
mod m {
    pub struct P { x: i64 }
    impl P {
        pub fn new(x: i64) -> P { P { x } }
        fn hidden(&self) -> i64 { self.x }
    }
}
fn main() {
    let p = m::P::new(5);
    println!("{}", p.hidden());
}
