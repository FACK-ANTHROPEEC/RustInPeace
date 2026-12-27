//@ error: E0308
fn main() {
    let f = |x: i32| -> i32 {
        if x > 0 { return false; }
        0
    };
    println!("{}", f(1));
}
