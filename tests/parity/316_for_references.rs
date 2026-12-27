fn bump(values: &mut [i32]) {
    for n in values { *n += 1; }
}

fn main() {
    let mut values = vec![1, 2];
    bump(&mut values);
    let borrowed = &values;
    for &n in borrowed { println!("{n}"); }
}
