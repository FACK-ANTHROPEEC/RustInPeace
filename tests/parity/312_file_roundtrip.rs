use std::fs;
fn main() -> std::io::Result<()> {
    fs::write("data.txt", "café\r\n猫")?;
    println!("{:?}", fs::read_to_string("data.txt")?);
    println!("{:?}", fs::read("data.txt")?);
    Ok(())
}
