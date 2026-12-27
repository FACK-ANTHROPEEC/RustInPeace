use word_index::{index, read_input};

fn main() -> Result<(), String> {
    let text = read_input()?;
    let words = index(&text);
    let hits: usize = words.values().map(|lines| lines.len()).sum();
    println!(
        "bytes={} lines={} words={} word_lines={}",
        text.len(),
        text.lines().count(),
        words.len(),
        hits
    );
    Ok(())
}
