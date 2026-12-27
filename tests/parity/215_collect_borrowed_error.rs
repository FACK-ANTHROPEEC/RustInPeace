fn read(data: &str) -> Result<Vec<i32>, &str> {
    data.lines().map(|s| s.parse::<i32>().map_err(|_| s)).collect()
}
fn main() {
    println!("{:?}", read("1\n2\nx"));
    println!("{:?}", read("3\r\n4\r\n"));
}
