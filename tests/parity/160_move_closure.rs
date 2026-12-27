fn main() {
    let mut count = 1;
    let mut next = move || { count += 1; count };
    println!("{} {} {}", next(), next(), count);
    let old = move || println!("{count}");
    count = 8;
    old();
    println!("{}", count);
}
