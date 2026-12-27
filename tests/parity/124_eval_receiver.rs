struct Counter(i32);
impl Counter {
    fn sum(&self, value: i32) -> i32 { self.0 + value }
}
fn build() -> Counter { println!("build"); Counter(3) }
fn main() {
    let v = build().sum({ println!("argument"); 2 });
    println!("{}", v);
}
