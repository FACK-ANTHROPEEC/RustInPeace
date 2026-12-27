fn hit(n: i32) -> i32 {
    println!("hit {n}");
    n
}

fn main() {
    println!("{1} {0} {1} {}", hit(1), hit(2));
    println!("{b:04} {a} {a}", a = hit(3), b = { hit(4) });
    assert!(true, "never {n}", n = hit(0));
}
