fn edit(x: &mut i32) -> &mut i32 { x }
fn read(x: &i32) -> i32 { *x }
fn main() {
    let mut x = 1;
    let r = edit(&mut x);
    *r += 2;
    let saved: &i32 = r;
    println!("{}", saved);
    let n = read(r);
    *r += n;
    println!("{}", x);
}
