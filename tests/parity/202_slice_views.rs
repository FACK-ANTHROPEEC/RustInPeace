fn main() {
    let data = [1, 2, 3];
    println!("{:?} {:?} {:?}", data.first(), data.last(), data.get(9));
    println!("{:?} {:?} {:?}", data.get(1..=2), data.get(1..8), data.get(..));
    if let Some((last, rest)) = data.split_last() {
        println!("{} {:?} {}", last, rest, rest.contains(&2));
    }
    let empty = Vec::<i32>::new();
    println!("{:?} {:?} {:?}", empty.first(), empty.split_first(), empty.split_last());
}
