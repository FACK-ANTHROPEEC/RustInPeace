#[derive(Debug)]
struct Token(i32);

impl Clone for Token {
    fn clone(&self) -> Self {
        println!("clone {}", self.0);
        Token(self.0 + 1)
    }
}

#[derive(Clone, Debug)]
struct Wrapper(Token);

fn main() {
    let token = Wrapper(Token(5));
    let mut items = vec![token; 3];
    items.resize(5, Wrapper(Token(8)));
    println!("{items:?}");
    println!("{:?}", items.iter().cloned().collect::<Vec<_>>());
}
