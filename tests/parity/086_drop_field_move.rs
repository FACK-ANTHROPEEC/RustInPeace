//@ error: E0509
struct Guard { name: String }
impl Drop for Guard {
    fn drop(&mut self) { println!("closing {}", self.name); }
}
fn main() {
    let g = Guard { name: String::from("example") };
    let name = g.name;
    println!("{}", name);
}
