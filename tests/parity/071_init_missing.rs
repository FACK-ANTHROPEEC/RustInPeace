//@ error: E0381
fn show(flag: bool) {
    let x: i32;
    if flag { x = 1; }
    println!("{}", x);
}
fn main() { show(true); }
