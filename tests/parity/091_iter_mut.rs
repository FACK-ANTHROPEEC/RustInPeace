fn replace(v: &mut Vec<i32>) { *v = vec![5, 8, 13]; }
fn main() {
    let mut v = vec![0];
    replace(&mut v);
    for n in v.iter_mut() { *n *= 3; }
    for n in &mut v { *n += 1; }
    v.iter_mut().for_each(|x| *x -= 2);
    println!("{:?}", v);
}
