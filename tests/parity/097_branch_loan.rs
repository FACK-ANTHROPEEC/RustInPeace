fn choose(flag: bool) {
    let mut s = String::from("first");
    let saved = &s;
    if flag {
        s.push_str("!");
    } else {
        println!("{}", saved);
    }
    s.push_str("?");
    println!("{}", s);
}
fn main() {
    choose(true);
    choose(false);
}
