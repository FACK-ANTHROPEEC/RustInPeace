fn shorten<'a: 'b, 'b>(a: &'a i32, b: &'b i32) -> &'b i32 {
    if *a < *b { a } else { b }
}
fn main() {
    let x = 9;
    let answer;
    {
        let y = 10;
        answer = *shorten(&x, &y);
    }
    println!("{}", answer);
}
