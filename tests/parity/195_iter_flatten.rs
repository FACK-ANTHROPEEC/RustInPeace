fn main() {
    let data = vec![vec![1, 2], vec![], vec![3]];
    println!("{:?}", data.into_iter().flatten().collect::<Vec<_>>());
    let maybe = [Some(1), None, Some(3)];
    println!("{:?}", maybe.into_iter().flatten().collect::<Vec<_>>());
    let pairs: Vec<_> = (1..4).flat_map(|n| vec![n, -n]).collect();
    let runs: Vec<_> = (1..4).flat_map(|n| 0..n).collect();
    println!("{:?} {:?}", pairs, runs);
}
