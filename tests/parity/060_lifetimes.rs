//@ 
// lifetime parameters are erased; references borrow strings and structs.
fn first<'a>(s: &'a str) -> &'a str {
    &s[0..3]
}
struct Holder<'a> {
    name: &'a str,
}
impl<'a> Holder<'a> {
    fn get(&self) -> &'a str { self.name }
    fn len(&self) -> i64 { self.name.len() as i64 }
}
fn main() {
    let text = String::from("hello world");
    let f = first(&text);
    println!("{}", f);
    let h = Holder { name: &text[6..] };
    println!("{} {}", h.get(), h.len());
}
