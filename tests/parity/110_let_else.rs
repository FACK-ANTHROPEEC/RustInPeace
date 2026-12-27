fn add(pair: Option<(i32, i32)>) -> i32 {
    let Some((first, second)) = pair else { return -1; };
    first + second
}
fn main() {
    println!("{} {}", add(Some((3, 4))), add(None));
    for input in [Some(2), None, Some(7)] {
        let Some(x) = input else { continue; };
        println!("{}", x);
    }
}
