// sum 0..2_000_000 with a while loop.
fn main() {
    let mut i = 0i64;
    let mut sum = 0i64;
    while i < 2000000 {
        sum = sum + i;
        i = i + 1;
    }
    println!("{}", sum);
}
