fn main() {
    let mut x = 1;
    let mut y = 2;
    let (r, s) = (&mut x, &mut y);
    *r += 3;
    *s += *r;
    let mut z = Some(1);
    if let Some(n) = &mut z { *n += 1; }
    if let Some(n) = Some(&mut x) { *n += 1; }
    println!("{} {} {:?}", x, y, z);
}
