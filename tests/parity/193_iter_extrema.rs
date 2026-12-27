fn main() {
    let a = [3, 1, 5];
    let product: i32 = a.iter().product();
    println!("{:?} {:?} {}", a.iter().min(), a.iter().max(), product);
    println!("{:?} {:?}", a.iter().min_by_key(|&&n| n % 2), a.iter().max_by_key(|&&n| n % 2));
    let empty = Vec::<i32>::new();
    println!("{:?} {} {}", empty.iter().min(), empty.iter().sum::<i32>(), empty.iter().product::<i32>());
    println!("{:?}", (0..10).reduce(|a, b| a + b));
}
