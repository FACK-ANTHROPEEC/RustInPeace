//@ error: E0515
fn read<'a>() -> Result<Vec<i32>, &'a str> {
    let text = String::from("1\n2\nx");
    text.lines().map(|s| s.parse::<i32>().map_err(|_| s)).collect()
}
fn main() {}
