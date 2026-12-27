pub fn parse_reading(text: &str) -> Result<i32, String> {
    match text.parse::<i32>() {
        Ok(n) => Ok(n),
        Err(_) => Err(format!("invalid reading: {}", text)),
    }
}

// Use the lower median for an even-sized sample.
pub fn summarize(values: &mut [i32]) -> Option<(i32, i32, i32)> {
    if values.is_empty() {
        return None;
    }
    values.sort_unstable();
    let last = values.len() - 1;
    Some((values[0], values[last / 2], values[last]))
}

#[cfg(test)]
mod tests;
