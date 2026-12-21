// the `?` operator: early return on None / Err without writing match every time.
fn add_opts(a: Option<i64>, b: Option<i64>) -> Option<i64> {
    let x = a?;
    let y = b?;
    Some(x + y)
}

fn word_value(s: &str) -> Result<i64, String> {
    if s == "one" {
        Ok(1)
    } else if s == "two" {
        Ok(2)
    } else {
        Err(format!("unknown word: {}", s))
    }
}

fn sum_words(a: &str, b: &str) -> Result<i64, String> {
    let x = word_value(a)?;
    let y = word_value(b)?;
    Ok(x + y)
}

fn main() {
    println!("{:?}", add_opts(Some(1), Some(2)));
    println!("{:?}", add_opts(Some(1), None));

    println!("{:?}", sum_words("one", "two"));
    match sum_words("one", "three") {
        Ok(v) => println!("ok {}", v),
        Err(e) => println!("err {}", e),
    }

    // `?` also works inside larger expressions, e.g. as a call argument
    println!("{:?}", add_opts(Some(10), add_opts(Some(20), Some(30))));
}
