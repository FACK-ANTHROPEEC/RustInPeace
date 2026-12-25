//@ error: E0004
// nested patterns: Some(true) + None is not exhaustive (Some(false) is missing)
fn main() {
    let o: Option<bool> = Some(true);
    let _ = match o {
        Some(true) => 1,
        None => 0,
    };
}
