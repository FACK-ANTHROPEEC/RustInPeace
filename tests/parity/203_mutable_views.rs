fn main() {
    let mut data = vec![1, 2, 3, 4, 5];
    if let Some((head, tail)) = data.split_first_mut() {
        *head += 7;
        tail.reverse();
    }
    if let Some(part) = data.get_mut(1..=3) {
        part.rotate_left(1);
    }
    *data.last_mut().unwrap() += 3;
    let first = data.get(0).copied();
    data.push(6);
    println!("{:?} {:?}", first, data);
}
