fn main() {
    let mut pairs = vec![(1, 2), (3, 4)];
    for (a, b) in pairs.iter_mut() {
        *a += *b;
        *b *= 2;
    }
    for &mut (a, b) in &mut pairs {
        println!("{a} {b}");
    }
}
