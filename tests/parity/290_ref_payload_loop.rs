fn main() {
    let mut n = Some(3);
    while let Some(ref mut x) = n {
        *x -= 1;
        if *x == 0 { break; }
    }
    println!("{n:?}");
}
