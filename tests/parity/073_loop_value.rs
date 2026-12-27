fn compute(last: i32) -> i32 {
    let mut i = 0;
    let total;
    loop {
        i += 1;
        if i < last { continue; }
        total = i;
        break;
    }
    let answer = loop {
        let part = loop { break total * 2; };
        if part > 5 { break part; }
        break 0;
    };
    answer + 1
}
fn main() { println!("{} {}", compute(2), compute(7)); }
