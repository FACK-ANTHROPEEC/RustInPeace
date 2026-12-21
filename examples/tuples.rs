// tuples, unit, destructuring let and tuple returns.
fn divmod(a: i64, b: i64) -> (i64, i64) {
    (a / b, a % b)
}

fn swap(p: (i64, i64)) -> (i64, i64) {
    let (a, b) = p;
    (b, a)
}

fn nothing() -> () {
}

fn main() {
    let (q, r) = divmod(17, 5);
    println!("17 / 5 = {} rem {}", q, r);

    let pair = (3, 4);
    let (mut x, mut y) = pair;
    x = x + 1;
    y = y * 2;
    println!("x = {}, y = {}", x, y);

    let (a, b) = swap((1, 2));
    println!("swapped = ({}, {})", a, b);

    let (_, second) = (10, 20);
    println!("second = {}", second);

    let triple: (i64, bool, String) = (7, true, String::from("seven"));
    let (num, flag, word) = triple;
    println!("num = {}, flag = {}, word = {}", num, flag, word);

    // unit: the type, the value and the pattern
    let unit: () = nothing();
    let () = unit;

    // tuple patterns in match
    match (1, 2) {
        (1, y) => println!("one and {}", y),
        (x, _) => println!("{}", x),
    }
}
