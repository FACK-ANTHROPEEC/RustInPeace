fn first<'a, 'b>(left: &'a i32, right: &'b i32) -> &'a i32 {
    println!("other {}", right);
    left
}
fn main() {
    let mut left = 5;
    let mut right = 7;
    let n = first(&left, &right);
    right += 1;
    println!("{} {}", n, right);
    left += 1;
    println!("{}", left);
}
