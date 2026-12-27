fn main() {
    let mut count = 0;
    let x: Vec<_> = (0..10).inspect(|_| count += 1).take(3).collect();
    println!("{:?} {}", x, count);
    let y = (0..7).map(|n| { println!("map {}", n); n * 2 }).rev().take(2).collect::<Vec<_>>();
    println!("{:?}", y);
    let z = (1..12).step_by(2).skip_while(|&x| x < 2).take_while(|&x| x != 9).collect::<Vec<_>>();
    println!("{:?}", z);
}
