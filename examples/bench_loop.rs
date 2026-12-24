// sum 0..2_000_000 with a while loop.
fn main() {
    let mut i = 0;
    let mut sum = 0;
    while i < 2000000 {
        sum = sum + i;
        i = i + 1;
    }
    println!("{}", sum);
}
