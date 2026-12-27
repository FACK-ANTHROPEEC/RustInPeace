#[derive(Debug)]
enum Event<T> { Message { key: i32, text: T }, Quit }
fn main() {
    let e = Event::Message { text: "hello", key: 3 };
    println!("{:?}", e);
    match e {
        Event::Message { key: 0, .. } => println!("zero"),
        Event::Message { text, key: k } => println!("{} {}", k, text),
        Event::Quit => println!("end"),
    }
}
