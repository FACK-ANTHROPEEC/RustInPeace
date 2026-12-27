fn choose(flag: bool) {
    let mut old = 1;
    let a = 5;
    let b = 8;
    let mut current = &old;
    println!("{}", current);
    old = 3;
    if flag {
        current = &a;
    } else {
        current = &b;
    }
    println!("{} {}", current, old);
}

fn main() {
    choose(true);
    choose(false);
}
