fn main() {
    let mut data = [1, 2, 3, 4, 5];
    for part in data.chunks_mut(2) { part.reverse(); }
    let sums = data.chunks_exact(2).map(|p| p.iter().sum::<i32>()).collect::<Vec<_>>();
    let delta = data.windows(2).map(|p| p[1] - p[0]).collect::<Vec<_>>();
    println!("{:?} {:?} {:?}", data, sums, delta);
}
