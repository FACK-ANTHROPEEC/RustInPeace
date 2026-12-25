//@ 
// supertraits, default methods, overriding, and dyn Trait dispatch.
trait Named {
    fn name(&self) -> String;
    fn greet(&self) -> String {
        let mut s = String::from("hi ");
        s.push_str(&self.name());
        s
    }
}
trait Hello: Named {
    fn hello(&self) -> String {
        let mut s = self.greet();
        s.push('!');
        s
    }
}
struct Person { name: String }
impl Named for Person {
    fn name(&self) -> String { self.name.clone() }
}
impl Hello for Person {}
struct Dog { name: String }
impl Named for Dog {
    fn name(&self) -> String { self.name.clone() }
}
impl Hello for Dog {
    fn hello(&self) -> String {
        let mut s = String::from("woof ");
        s.push_str(&self.name());
        s
    }
}
fn cheer<T: Hello>(x: &T) -> String {
    let mut s = x.hello();
    s.push_str(" :)");
    s
}
fn main() {
    let p = Person { name: String::from("ada") };
    let d = Dog { name: String::from("rex") };
    println!("{}", p.greet());
    println!("{}", cheer(&p));
    println!("{}", cheer(&d));
    let pets: Vec<Box<dyn Hello>> = vec![
        Box::new(Person { name: String::from("bob") }),
        Box::new(Dog { name: String::from("fido") }),
    ];
    for pet in &pets {
        println!("{}", pet.hello());
    }
}
