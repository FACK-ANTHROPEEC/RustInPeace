fn main() {
    /* nested /* inner */ outer */
    let r#type = 0xf32;
    let escaped = "\x41\u{1f_40d}";
    let raw = r##"two "# marks and \n"##;
    let continued = "left\
        right";
    println!("{} {} {} {:?} {}", r#type, escaped, '\u{56fd}', raw, continued);
}
