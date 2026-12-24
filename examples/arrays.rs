fn sum(xs: [i64; 4]) -> i64 {
    let mut total = 0;
    let mut i = 0;
    while i < xs.len() {
        total = total + xs[i];
        i = i + 1;
    }
    total
}

fn main() {
    let nums: [i64; 4] = [10, 20, 30, 40];
    println!("nums = {:?}", nums);
    println!("len = {}, sum = {}", nums.len(), sum(nums));
    println!("nums[1] = {}", nums[1]);

    let zeros = [0; 5];
    println!("zeros = {:?}, empty = {}", zeros, zeros.is_empty());

    let mut buf = [1, 2, 3, 4, 5];
    buf[2] = 99;
    buf[0] = buf[0] + 5;
    println!("buf = {:?}", buf);

    let grid: [[i64; 2]; 3] = [[1, 2], [3, 4], [5, 6]];
    println!("grid[1][0] = {}", grid[1][0]);

    let mut total = 0;
    for x in nums {
        total = total + x;
    }
    println!("for total = {}", total);

    let doubled: Vec<i64> = nums.iter().map(|x| x * 2).collect();
    println!("doubled = {:?}", doubled);

    let words: [String; 2] = [String::from("hi"), String::from("there")];
    println!("words = {:?}", words);
    println!("joined = {}", format!("{}-{}", words[0], words[1]));

    let opt = Some(7);
    println!("matches some = {}", matches!(opt, Some(_)));
    println!("matches none = {}", matches!(opt, None));
    println!("matches range = {}", matches!(42, 1 | 42));
}
