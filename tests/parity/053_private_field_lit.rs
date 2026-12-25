//@ error: E0451
// constructing a struct literal with a private field.
mod m {
    pub struct P { x: i64, pub y: i64 }
}
fn main() {
    let p = m::P { x: 1, y: 2 };
    println!("{}", p.y);
}
