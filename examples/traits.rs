// traits: `trait` declarations, `impl Trait for Type`, `T: Trait` bounds and
// static dispatch. A trait-flavoured rewrite of enum_match.rs: shapes are
// separate structs that each implement `Area`, and generic functions call
// trait methods through a `T: Area` bound.

trait Area {
    fn area(&self) -> f64;
    fn label(&self) -> String;
}

struct Circle {
    r: f64,
}

struct Rect {
    w: f64,
    h: f64,
}

struct Empty {}

impl Area for Circle {
    fn area(&self) -> f64 {
        3.14159 * self.r * self.r
    }
    fn label(&self) -> String {
        String::from("circle")
    }
}

impl Area for Rect {
    fn area(&self) -> f64 {
        self.w * self.h
    }
    fn label(&self) -> String {
        String::from("rect")
    }
}

impl Area for Empty {
    fn area(&self) -> f64 {
        0.0
    }
    fn label(&self) -> String {
        String::from("empty")
    }
}

fn report<T: Area>(shape: &T) {
    println!("{}: area = {:.2}", shape.label(), shape.area());
}

fn bigger<T: Area>(a: &T, b: &T) -> f64 {
    let x = a.area();
    let y = b.area();
    if x > y { x } else { y }
}

// a generic struct can carry a trait bound, and its impl can call trait
// methods on `T` through that bound
struct Wrapper<T: Area> {
    inner: T,
}

impl<T: Area> Wrapper<T> {
    fn score(&self) -> f64 {
        self.inner.area()
    }
}

trait Counter {
    fn bump(&mut self) -> i64;
}

struct Tally {
    n: i64,
}

impl Counter for Tally {
    fn bump(&mut self) -> i64 {
        self.n = self.n + 1;
        self.n
    }
}

fn main() {
    let c = Circle { r: 1.0 };
    let r = Rect { w: 3.0, h: 4.0 };
    let e = Empty {};
    report(&c);
    report(&r);
    report(&e);

    let r2 = Rect { w: 2.0, h: 9.0 };
    println!("biggest = {:.2}", bigger(&r2, &r));
    println!("direct = {:.2}", r.area());

    let w = Wrapper { inner: Rect { w: 2.0, h: 5.0 } };
    println!("wrapper score = {:.2}", w.score());

    let mut t = Tally { n: 0 };
    let first = t.bump();
    let second = t.bump();
    println!("bump: {} then {}", first, second);
}
