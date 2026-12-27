fn main() {
    let mut a = 1;
    let mut b = 10;
    let mut parent = &mut a;
    let child = &mut *parent;
    parent = &mut b;
    *child += 2;
    *parent += 4;
    println!("{} {}", child, parent);
}
