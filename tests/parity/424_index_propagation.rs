fn main() {
    let mut counts = [0; 6];
    for step in 1..7 {
        let mut n = step;
        while n <= 6 {
            counts[n - 1] += 1;
            n += step;
        }
    }
    println!("{counts:?}");
}
