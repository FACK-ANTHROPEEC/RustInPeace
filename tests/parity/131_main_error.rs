//@ exit: 1
fn read() -> Result<i32, String> {
    println!("reading");
    Err(String::from("missing data"))
}
fn main() -> Result<(), String> {
    let data = read()?;
    println!("{}", data);
    Ok(())
}
