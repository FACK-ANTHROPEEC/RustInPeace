// Closures + eager iterator adapters.
// `.map().filter().enumerate().sum().collect()` all return eager lists under
// the hood -- lazy evaluation is an optimization, and we don't do those here.

fn apply(f: fn(i64) -> i64, x: i64) -> i64 {
    f(x)
}

fn main() {
    let nums: Vec<i64> = vec![1, 2, 3, 4, 5, 6];

    let doubled: Vec<i64> = nums.iter().map(|x| x * 2).collect();
    println!("doubled = {:?}", doubled);

    let evens: Vec<i64> = nums.iter().filter(|x| x % 2 == 0).collect();
    println!("evens = {:?}", evens);

    let squares = nums.iter().map(|x| x * x).sum();
    println!("sum of squares = {}", squares);

    let total: i64 = nums.iter().sum();
    println!("sum = {}", total);

    for (i, x) in nums.iter().enumerate() {
        println!("{}: {}", i, x);
    }

    let indexed: Vec<(usize, i64)> = nums.iter().enumerate()
        .filter(|(i, _)| i % 2 == 0)
        .map(|(i, x)| (i, x * 10))
        .collect();
    println!("indexed = {:?}", indexed);

    let weighted: i64 = nums.iter().enumerate().map(|(i, x)| (i as i64) * x).sum();
    println!("weighted sum = {}", weighted);

    let k = 3;
    let over: Vec<i64> = nums.iter().filter(|x| x > k).collect();
    println!("over {} = {:?}", k, over);

    // block-bodied closure: `if` is a value, just like anywhere else
    let signs: Vec<i64> = nums.iter().map(|x| {
        if x % 2 == 0 { x } else { -x }
    }).collect();
    println!("signs = {:?}", signs);

    // closure stored in a variable, then called and passed to a function
    let triple = |x: i64| x * 3;
    println!("triple(4) = {}", triple(4));
    println!("apply = {}", apply(|x| x + 1, 10));

    let odd_count = nums.iter().filter(|x| x % 2 != 0).count();
    println!("odd count = {}", odd_count);

    let first_three: Vec<i64> = nums.iter().take(3).collect();
    let from_three: Vec<i64> = nums.iter().skip(3).collect();
    let reversed: Vec<i64> = nums.iter().rev().collect();
    println!("take 3 = {:?}, skip 3 = {:?}, rev = {:?}", first_three, from_three, reversed);

    let prices: Vec<f64> = vec![1.5, 2.5, 3.0];
    let bill = prices.iter().map(|p| p * 2.0).sum();
    println!("bill = {:.2}", bill);

    // adapters work on `chars()` too
    let vowels = "rust in peace".chars()
        .filter(|c| c == 'a' || c == 'e' || c == 'i' || c == 'o' || c == 'u')
        .count();
    println!("vowels = {}", vowels);

    for (i, c) in "hi".chars().enumerate() {
        println!("char {} = {}", i, c);
    }
}
