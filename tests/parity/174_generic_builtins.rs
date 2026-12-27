use std::collections::HashMap;
fn main() {
    let mut values = Vec::<Vec<u8>>::with_capacity(2);
    values.push(vec![2, 4]);
    let mut labels = HashMap::<i32, String>::new();
    labels.insert(42, String::from("hello"));
    let tag = Box::<i32>::new(7);
    println!("{:?} {} {:?} {}", values, labels.len(), labels.get(&42), *tag);
}
