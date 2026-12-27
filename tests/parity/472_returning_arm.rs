fn choose(stop: bool) -> i32 {
    let mut n = 1;
    let view = &n;
    match stop {
        true => {
            n = 9;
            return n;
        }
        false => {}
    }
    *view
}

fn main() {
    println!("{} {}", choose(true), choose(false));
}
