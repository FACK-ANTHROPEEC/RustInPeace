use word_index::{index, read_input};

fn main() -> Result<(), String> {
    let text = read_input()?;
    for (word, rows) in index(&text) {
        let numbers: Vec<String> = rows.iter().map(|n| n.to_string()).collect();
        println!("{word}\t{}", numbers.join(","));
    }
    Ok(())
}
