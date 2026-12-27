fn choose(flag: bool) {
    let mut x = 1;
    let mut y = 3;
    let a = &mut x;
    let b = &mut y;
    let slot: &mut i32 = if flag { a } else { b };
    *slot += 10;
    let second: &mut i32 = match flag {
        true => b,
        false => a,
    };
    *second += 2;
    println!("{} {}", a, b);
}

fn main() {
    choose(true);
    choose(false);
}
