//@ error: E0277
fn main() {
    let mut table = std::collections::HashMap::new();
    table.insert(2.5, true);
}
