//@ error: E0277
// `?` requires a `From` impl between the two error types.
fn bad() -> Result<i32, bool> { Err(true) }
fn f() -> Result<i32, String> {
    let x = bad()?;
    Ok(x)
}
fn main() {
    let _ = f();
}
