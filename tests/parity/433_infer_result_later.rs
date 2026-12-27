fn empty<T>() -> Vec<T> { Vec::new() }
fn choose<T>(item: Option<T>, fallback: T) -> T { item.unwrap_or(fallback) }

fn main() {
    let mut bytes = empty();
    let mut names = empty();
    let missing = None;
    bytes.push(choose(missing, 42u8));
    names.push(String::from("test"));
    println!("{} {}", bytes[0], names[0]);
}
