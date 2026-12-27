fn main() {
    let rows = "a\nb\r\n\nc\r".lines().collect::<Vec<_>>();
    println!("{:?}", rows);
    let fields = "a:b:c";
    println!("{:?} {:?}", fields.split_once(':'), fields.rsplit_once(':'));
    println!("{:?} {:?}", fields.strip_prefix("a:"), fields.strip_suffix(":c"));
    let text = " x\t y\u{3000}z ";
    println!("{:?}", text.split_whitespace().collect::<Vec<_>>());
    println!("{:?}", text.split_ascii_whitespace().collect::<Vec<_>>());
}
