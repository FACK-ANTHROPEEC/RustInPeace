// char literals, String methods, and inline format captures.
fn count_vowels(s: &str) -> i64 {
    let mut n = 0;
    for c in s.chars() {
        if c == 'a' || c == 'e' || c == 'i' || c == 'o' || c == 'u' {
            n = n + 1;
        }
    }
    n
}

fn is_digit_char(c: char) -> bool {
    match c {
        '0' | '1' | '2' | '3' | '4' | '5' | '6' | '7' | '8' | '9' => true,
        _ => false,
    }
}

fn main() {
    let name = String::from("  RustInPeace  ");
    let trimmed = name.trim();
    println!("trimmed = `{trimmed}`");

    let shouting = trimmed.to_uppercase();
    println!("upper = {shouting}, lower = {}", shouting.to_lowercase());
    println!("contains Peace: {}", trimmed.contains("Peace"));
    println!("starts with Rust: {}", trimmed.starts_with("Rust"));
    println!("ends with Peace: {}", trimmed.ends_with("Peace"));

    let mut line = String::from("a,b,c");
    line.push('!');
    println!("line = {line}, len = {}", line.len());

    let parts: Vec<&str> = line.split(",").collect();
    println!("parts = {parts:?}");
    for p in parts {
        println!("part: {p}");
    }

    let replaced = String::from("hello world").replace("world", "rust");
    println!("{replaced}");

    let n = String::from("42").parse::<i64>().unwrap();
    println!("parsed + 1 = {}", n + 1);
    match String::from("4x2").parse::<i64>() {
        Ok(v) => println!("unexpected {v}"),
        Err(e) => println!("parse error: {e}"),
    }

    println!("vowels in RustInPeace = {}", count_vowels("RustInPeace"));

    let c = 'x';
    println!("char {c} is digit? {}", is_digit_char(c));
    println!("'3' is digit? {}", is_digit_char('3'));

    // inline captures mixed with positional args, and format specs
    let pi = 3.14159;
    let flag = true;
    let v = vec![1, 2, 3];
    println!("{pi:.2} {flag} {v:?} {}", 99);
}
