#[derive(Debug)]
struct Frame<T> {
    id: i8,
    samples: Vec<Option<T>>,
}

#[derive(Debug)]
enum Event<T> { Point(f32, T), End }

fn main() {
    let f = Frame { id: -1, samples: vec![Some(1.1f32), None] };
    println!("{f:?} {f:x?}");
    let mut events = vec![Event::Point(1.2, 0.3f32)];
    events.push(Event::End);
    println!("{events:#?}");
    println!("{:?}", Event::Point(0.4, 0.10000000149011612f64));
}
