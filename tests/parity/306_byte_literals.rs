fn main() {
    let data: &[u8] = b"A\xff\0";
    let raw = br#"\"ok""#;
    println!("{data:?} {raw:?} {}", b'\x7f');
    for &byte in b"AZ" {
        println!("{}", byte as char);
    }
}
