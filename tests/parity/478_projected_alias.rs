fn main() {
    let mut x = 3;
    let y = 5;
    let pair = (&x, &y);
    let (_, keep) = pair;
    x = 8;
    println!("{} {}", x, keep);
}
