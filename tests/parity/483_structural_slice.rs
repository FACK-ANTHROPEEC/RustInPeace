fn edges(xs: &[i32]) -> i32 {
    match xs {
        [] => 0,
        [x] => *x,
        [a, mid @ .., b] => *a + *b + mid.len() as i32,
    }
}

fn main() {
    let mut a = [10, 20, 30, 40];
    let before = a;
    let [head, body @ .., last] = &mut a;
    *head += 1;
    body[0] += 3;
    *last -= 2;
    for i in 0..=4 {
        println!("{} {}", edges(&before[..i]), edges(&a[..i]));
    }
    let [first, center @ .., _] = a;
    println!("{} {:?}", first, center);
}
