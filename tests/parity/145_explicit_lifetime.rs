//@ error: E0621
fn choose<'a>(a: &'a i32, b: &i32) -> &'a i32 {
    if *a > *b { a } else { b }
}
fn main() {}
