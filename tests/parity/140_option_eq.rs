fn main() {
    assert_eq!(Some((1, 2)), Some((1, 2)));
    assert_ne!(Some("x"), Some("y"));
    let r: Result<i32, String> = Err(String::from("oops"));
    println!("{}", r == Err(String::from("oops")));
}
