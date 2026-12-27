fn tap(x: i32) -> i32 { println!("tap {}", x); x }
fn show(a: i32, b: i32, c: i32) { println!("show {} {} {}", a, b, c); }
fn main() {
    show(tap(1), { println!("block"); tap(2) }, tap(3));
    println!("sum {}", tap(4) + { println!("next"); tap(5) });
    println!("print {} {}", tap(6), if true { tap(7) } else { tap(8) });
    let mut n = 9;
    show(n, { n += 1; n }, { n += 1; n });
}
