use std::fs::{self, File};

fn main() {
    let name = "bad\0filename";
    println!("{} {}", File::open(name).is_err(), File::create(name).is_err());
    println!("{} {}", fs::read(name).is_err(), fs::read_to_string(name).is_err());
    println!("{}", fs::write(name, b"test").is_err());
}
