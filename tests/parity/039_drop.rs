//@ args:
//@ stdin:
struct Noisy(i32);
impl Drop for Noisy {
    fn drop(&mut self) {
        println!("drop {}", self.0);
    }
}
struct Wrap { inner: Noisy, tag: i32 }
fn f() -> Noisy {
    let x = Noisy(5);
    x
}
fn main() {
    let a = Noisy(1);
    let b = Noisy(2);
    println!("main start");
    {
        let c = Noisy(3);
        println!("in block");
    }
    let d = Noisy(4);
    std::mem::drop(d);
    let w = Wrap { inner: Noisy(6), tag: 0 };
    let e = f();
    println!("end {} {}", e.0, w.tag);
}
