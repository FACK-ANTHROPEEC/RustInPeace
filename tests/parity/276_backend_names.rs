fn _rp_println(n: i32) -> i32 { n + 7 }
fn class(n: i32) -> i32 { n + 1 }
fn class_(n: i32) -> i32 { n + 3 }
struct Odd { __class__: i32, __dict__: i32 }

fn main() {
    let mut v = Odd { __class__: class(4), __dict__: class_(1) };
    v.__class__ += _rp_println(1);
    let __debug__ = false;
    println!("{} {} {__debug__}", v.__class__, v.__dict__);
}
