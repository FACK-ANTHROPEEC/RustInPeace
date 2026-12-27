//@ exit: 1
fn main() -> Result<Result<(), &'static str>, String> {
    Ok(Err("bad state"))
}
