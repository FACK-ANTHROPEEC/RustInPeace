//@ 
// modules, pub items, pub(crate)/pub(super), re-exports and private fields.
mod geo {
    pub struct Point { x: i64, pub y: i64 }
    impl Point {
        pub fn new(x: i64, y: i64) -> Point { Point { x, y } }
        pub fn sum(&self) -> i64 { self.x + self.y }
        fn inner_only(&self) -> i64 { self.x * 2 }
        pub fn twice(&self) -> i64 { self.inner_only() }
    }
    fn helper(n: i64) -> i64 { n + 1 }
    pub fn bump(n: i64) -> i64 { helper(n) }
    pub(crate) fn crate_wide() -> i64 { 7 }
    pub mod deep {
        pub fn peek() -> i64 { super::helper(10) }
    }
}
mod wrap {
    pub use crate::geo::bump as inc;
}
fn main() {
    let p = geo::Point::new(3, 4);
    println!("{} {} {}", p.y, p.sum(), p.twice());
    println!("{} {} {} {}", geo::bump(1), wrap::inc(2), geo::crate_wide(), geo::deep::peek());
}
