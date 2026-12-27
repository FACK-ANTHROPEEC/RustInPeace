//! Summarize integer readings supplied on the command line.
mod stats;

use stats::{parse_reading, summarize};

fn main() -> Result<(), String> {
    let mut values = Vec::new();
    for arg in std::env::args().skip(1) {
        values.push(parse_reading(&arg)?);
    }
    let Some((low, median, high)) = summarize(&mut values) else {
        return Err(String::from("provide at least one reading"));
    };
    println!(
        "count={} min={} median={} max={}",
        values.len(),
        low,
        median,
        high
    );
    Ok(())
}
