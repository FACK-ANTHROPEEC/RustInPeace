fn main() {
    let empty = [String::from("unused"); 0];
    let one = [String::from("once"); 1];
    println!("{empty:?} {one:?}");
}
