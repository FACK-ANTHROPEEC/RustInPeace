use std::path::PathBuf;
use std::fs;

fn main() -> std::io::Result<()> {
    let mut path = PathBuf::new();
    path.push("测量.txt");
    fs::write(&path, "Rust 🦀")?;
    println!("{} {} {} {}", path.exists(), path.is_file(), path.is_dir(), path.display());
    let text = fs::read_to_string(path.as_path())?;
    println!("{} {}", text, fs::read(&path)?.len());
    path.clear();
    println!("{} {:?}", path.pop(), path.parent());
    Ok(())
}
