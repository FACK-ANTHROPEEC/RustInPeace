use std::collections::BTreeMap;

pub type Index = BTreeMap<String, Vec<usize>>;

#[cfg(feature = "lowercase")]
fn normalize(word: String) -> String {
    word.to_lowercase()
}

#[cfg(not(feature = "lowercase"))]
fn normalize(word: String) -> String {
    word
}

pub fn index(text: &str) -> Index {
    let mut by_word = Index::new();
    for (row, line) in text.lines().enumerate() {
        let number = row + 1;
        let mut word = String::new();
        // A final separator also flushes a word at the end of the line.
        for ch in line.chars().chain(std::iter::once(' ')) {
            if ch.is_alphanumeric() || ch == '_' {
                word.push(ch);
            } else if !word.is_empty() {
                let key = normalize(std::mem::take(&mut word));
                let rows = by_word.entry(key).or_default();
                if rows.last() != Some(&number) {
                    rows.push(number);
                }
            }
        }
    }
    by_word
}

#[test]
fn repeated_on_one_line() {
    let entries = index("a a a\n\na b");
    assert_eq!(entries.get("a"), Some(&vec![1, 3]));
    assert_eq!(entries.get("b"), Some(&vec![3]));
}

#[test]
fn empty_input() {
    assert!(index("").is_empty());
    assert!(index("  .\n!!").is_empty());
}
