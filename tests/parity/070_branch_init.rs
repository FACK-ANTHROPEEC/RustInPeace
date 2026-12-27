fn word(flag: bool) -> String {
    let text;
    if flag { text = String::from("yes"); } else { text = String::from("no"); }
    text
}
fn classify(x: i32) -> u8 {
    let result: u8;
    match x {
        0 => result = 1,
        1 => return 2,
        _ => result = 3,
    }
    result
}
fn main() {
    println!("{} {} {} {} {}", word(true), word(false), classify(0), classify(1), classify(8));
}
