enum State<T> { Ready(T), Idle }
type Job = State<u8>;
type Message<T> = Option<T>;

fn main() {
    let job = Message::Some(Job::Ready(23));
    match job {
        Message::Some(Job::Ready(x)) => println!("{x}"),
        Message::Some(Job::Idle) | Message::None => println!("wait"),
    }
}
