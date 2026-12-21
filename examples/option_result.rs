// Option, Result, and matching on both.
fn div(a: i64, b: i64) -> Result<i64, String> {
    if b == 0 {
        Err(String::from("division by zero"))
    } else {
        Ok(a / b)
    }
}

fn main() {
    match div(10, 2) {
        Ok(v) => println!("10 / 2 = {}", v),
        Err(e) => println!("error: {}", e),
    }
    match div(1, 0) {
        Ok(v) => println!("1 / 0 = {} (unexpected)", v),
        Err(e) => println!("error: {}", e),
    }

    let x: Option<i64> = None;
    match x {
        Some(v) => println!("some {}", v),
        None => println!("none, as expected"),
    }

    let y = Some(42);
    println!("y = {:?}, y.unwrap() = {}", y, y.unwrap());
}
