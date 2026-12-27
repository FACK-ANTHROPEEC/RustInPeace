enum Event<T> { Data(T), Done }
fn main() {
    let a = Option::<u8>::Some(4);
    let b = None::<i32>;
    let c = Option::None::<bool>;
    let success = Ok::<_, &str>(2);
    let failure = Result::<u8, &str>::Err("bad");
    println!("{:?} {:?} {:?} {:?} {:?}", a, b, c, success, failure);
    let e = Event::<u8>::Data(4);
    if let Event::Data(x) = e { println!("{}", x); }
    let end = Event::<u8>::Done;
    if let Event::Done = end { println!("done"); }
}
