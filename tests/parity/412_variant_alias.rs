enum Event { Empty, Score(i32) }
use Event::Score as Points;
fn main() {
    let e = Points(7);
    match e { Event::Empty => {}, Points(n) => println!("{n}") }
}
