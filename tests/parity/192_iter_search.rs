fn main() {
    let data = [8, 7, 4, 3, 5];
    let mut it = data.iter();
    println!("{:?} {:?}", it.find(|&&v| v < 8), it.next());
    println!("{:?} {:?}", it.position(|&v| v == 3), it.next());
    let mut calls = 0;
    let n = (1..8).find_map(|i| {
        calls += 1;
        if i > 3 { Some(i * 2) } else { None }
    });
    println!("{:?} {}", n, calls);
}
