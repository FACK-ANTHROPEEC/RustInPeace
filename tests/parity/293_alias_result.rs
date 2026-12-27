type Result<T> = std::result::Result<T, String>;

fn square(x: u8) -> Result<u16> {
    Ok((x as u16) * (x as u16))
}

fn main() -> Result<()> {
    println!("{}", square(20)?);
    Ok(())
}
