use word_index::index;

#[test]
fn unicode_words_and_crlf() {
    let words = index("猫 🦀 café\r\n\r\n猫 and the_cat");
    assert_eq!(words.get("猫"), Some(&vec![1, 3]));
    assert_eq!(words.get("the_cat"), Some(&vec![3]));
    assert_eq!(words.get("café"), Some(&vec![1]));
}

#[test]
fn case_policy() {
    let words = index("Rust rust");
    if cfg!(feature = "lowercase") {
        assert_eq!(words.len(), 1);
    } else {
        assert_eq!(words.len(), 2);
    }
}
