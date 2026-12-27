const NAME: &str = concat!("build-", 0xff, '-', 3.20, '-', true);
fn main() {
    println!(concat!("{} ", "{}"), NAME, stringify!(a::b(x, y)));
    println!("{}", stringify!(some   tokens + r#"raw"#));
}
