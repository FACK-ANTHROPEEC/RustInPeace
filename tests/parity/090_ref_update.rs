fn add(int: &mut i32, delta: i32) { *int += delta; }
fn main() {
    let mut pair = (3, 4);
    let left = &mut pair.0;
    let right = &mut pair.1;
    add(left, *right);
    let next: &mut i32 = left;
    *next *= 2;
    *right += 1;
    add(left, 1);
    println!("{} {}", pair.0, pair.1);
}
