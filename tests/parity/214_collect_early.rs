fn main() {
    let mut calls = 0;
    let result = "1   2  no  4".split_whitespace().map(|word| {
        calls += 1;
        word.parse::<i32>().map_err(|_| "invalid")
    }).collect::<Result<Vec<_>, _>>();
    println!("{:?} {}", result, calls);
    let some: Option<Vec<i32>> = [Some(2), Some(4), None].into_iter().collect();
    println!("{:?}", some);
}
