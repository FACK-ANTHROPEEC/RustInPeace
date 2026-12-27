//@ error: E0382
struct Pair { a: String, b: String }
fn main() {
    let p = Pair { a: String::new(), b: String::new() };
    let _a = p.a;
    println!("{}", p.b);
    drop(p);
}
