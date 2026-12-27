fn main() {
    let mut values: Vec<u8> = vec![0];
    values.extend(Some(1));
    values.extend(2..4);
    values.extend(&[4u8, 5]);
    println!("{values:?}");
}
