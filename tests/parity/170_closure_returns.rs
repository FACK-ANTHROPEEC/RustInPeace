fn main() {
    let abs = |x: i32| {
        if x > 0 { return x; }
        -x
    };
    let checked = |value: Option<i32>| -> Option<i32> {
        let n = value?;
        if n == 0 { return None; }
        Some(abs(n))
    };
    println!("{:?} {:?} {:?}", checked(Some(-4)), checked(Some(0)), checked(None));
    let early = || { return 3; };
    println!("{}", early());
}
