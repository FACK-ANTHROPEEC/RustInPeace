struct Wrapper<T>(Box<T>);
struct Tree { children: Vec<Tree>, parent: Option<Wrapper<Tree>> }
fn main() {
    let t = Tree { children: Vec::new(), parent: None };
    println!("{}", t.children.len());
}
