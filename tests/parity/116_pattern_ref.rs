fn main() {
    let mut opt = Some(4);
    if let Some(value) = &mut opt { *value *= 3; }
    println!("{:?}", opt);
    let mut t = (1, 2);
    let (a, b) = &mut t;
    *a += 2;
    *b *= *a;
    println!("{:?}", t);
}
