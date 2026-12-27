mod inner {
    pub enum E { A, B(i32) }
    use E::*;
    pub fn show() {
        for v in [A, B(3)] {
            println!("{}", match v { A => 0, B(n) => n });
        }
    }
}
fn main() { inner::show(); }
