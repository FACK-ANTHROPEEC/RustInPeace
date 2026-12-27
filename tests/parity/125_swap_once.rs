fn index() -> usize { println!("index"); 0 }
fn main() {
    let mut values = vec![3];
    let mut other = 9;
    std::mem::swap(&mut values[index()], &mut other);
    println!("{} {}", values[0], other);
    let mut t = (11, 12);
    std::mem::swap(&mut t.0, &mut t.1);
    println!("{:?}", t);
}
