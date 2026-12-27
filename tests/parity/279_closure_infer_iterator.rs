fn main() {
    let double = |x| x * 2;
    let values: Vec<i32> = (2..6).map(double).collect();
    println!("{values:?}");
}
