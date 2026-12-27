#[derive(Debug, Default)]
enum Status { Ready, #[default] Idle }

#[derive(Debug, Default)]
struct Queue<T> {
    state: Status,
    item: T,
    pending: Vec<T>,
}

fn main() {
    let mut queue = Queue::<String>::default();
    queue.item.push_str("now");
    queue.pending.push(String::from("later"));
    queue.state = Status::Ready;
    let saved = std::mem::take(&mut queue);
    println!("{saved:?} {queue:?}");
}
