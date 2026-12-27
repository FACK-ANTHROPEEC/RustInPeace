fn main() {
    let mut n = 0;
    let a = false && { n += 1; true };
    let b = true || { n += 2; false };
    let c = true && { n += 4; false };
    let d = false || { n += 8; true };
    println!("{} {} {} {} {}", a, b, c, d, n);
}
