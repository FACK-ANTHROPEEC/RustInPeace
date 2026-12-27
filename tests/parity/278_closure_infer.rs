fn apply(x: i32) -> i32 {
    let add = |n| n + 1;
    add(x)
}

fn main() {
    let sum = |x, y| x + y;
    let id = |x| x;
    let first = sum(2, 5);
    let second = sum(3u16, 9);
    println!("{first} {second} {} {}", apply(3), id(String::from("rust")));
}
