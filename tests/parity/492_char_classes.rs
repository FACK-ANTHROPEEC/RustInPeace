fn main() {
    let mut totals = [0; 5];
    for n in 0..=255 {
        let c = n as u8 as char;
        let flags = [c.is_ascii_punctuation(), c.is_ascii_whitespace(),
                     c.is_whitespace(), c.is_control(), c.is_numeric()];
        for i in 0..5 {
            if flags[i] {
                totals[i] += n + 1;
            }
        }
    }
    println!("{:?}", totals);
    for c in ['²', 'Ⅷ', '𝟜', '⅔', '萬', '零', '㊿', 'δ', '。'] {
        println!("{} {} {}", c.is_numeric(), c.is_alphabetic(), c.is_alphanumeric());
    }
}
