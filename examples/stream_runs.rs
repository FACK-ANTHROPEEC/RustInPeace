// Print one reading and its run length per line.
fn main() {
    fn summarize(values: &[i32]) {
        let [first, tail @ ..] = values else { return; };
        let mut current = *first;
        let mut count: usize = 1;
        for &next in tail {
            if current == next {
                count += 1;
            } else {
                println!("{} {}", current, count);
                (current, count) = (next, 1);
            }
        }
        println!("{} {}", current, count);
    }

    let mut values = Vec::new();
    for arg in std::env::args().skip(1) {
        values.push(arg.parse::<i32>().unwrap());
    }
    summarize(&values);
}
