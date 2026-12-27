const fn sum(mut n: i32) -> i32 {
    let mut acc = 0;
    while n > 0 {
        n -= 1;
        if n == 2 { continue; }
        acc += n;
    }
    acc
}

const fn first(n: i32) -> i32 {
    let mut i = 0;
    loop {
        if i >= n { break i * 2; }
        i += 1;
    }
}

const N: i32 = sum(5) + first(3);
const MSG: &str = match N { 14 => "yes", _ => "no" };

fn main() { println!("{N} {MSG}"); }
