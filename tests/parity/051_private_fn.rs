//@ error: E0603
// calling a private function from outside its module.
mod inner {
    fn secret() -> i64 { 1 }
    pub fn open() -> i64 { secret() }
}
fn main() {
    println!("{}", inner::open());
    println!("{}", inner::secret());
}
