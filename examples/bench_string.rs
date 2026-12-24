// push a 4-byte string 20_000 times.
fn main() {
    let mut s = String::from("");
    let mut i = 0;
    while i < 20000 {
        s.push_str("rust");
        i = i + 1;
    }
    println!("{}", s.len());
}
