//@ args:
//@ stdin:
// `?` converts the error via From: custom impl, String from &str, integer widening.
#[derive(Debug)]
struct Low {}
#[derive(Debug)]
struct High { code: i32 }

impl From<Low> for High {
    fn from(v: Low) -> High {
        let _ = v;
        High { code: 42 }
    }
}

fn low() -> Result<i32, Low> { Err(Low {}) }
fn mid() -> Result<i32, High> {
    let x = low()?;
    Ok(x + 1)
}
fn word(s: &str) -> Result<i32, &str> {
    if s == "one" { Ok(1) } else { Err("bad word") }
}
fn word2(s: &str) -> Result<i32, String> {
    let x = word(s)?;
    Ok(x)
}
fn small() -> Result<i32, u8> { Err(3u8) }
fn wide() -> Result<i32, u32> {
    let x = small()?;
    Ok(x)
}

fn main() {
    match mid() {
        Ok(v) => println!("ok {}", v),
        Err(e) => println!("err {:?}", e),
    }
    match word2("one") {
        Ok(v) => println!("ok {}", v),
        Err(e) => println!("err {}", e),
    }
    println!("{:?}", wide());
}
