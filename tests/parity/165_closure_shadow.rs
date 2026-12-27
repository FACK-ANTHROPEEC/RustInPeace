fn main() {
    let mut x = 1;
    let add = |n: i32| { let x = 9; x + n };
    x += 2;
    let mut increment = || { x += 1; x };
    println!("{} {} {}", increment(), add(3), x);
    x += 5;
    println!("{}", x);
}
