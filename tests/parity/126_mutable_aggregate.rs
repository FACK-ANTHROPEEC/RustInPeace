fn overwrite(dst: &mut Option<i32>, n: i32) { *dst = Some(n); }
fn rotate(pair: &mut (i32, i32)) { *pair = (pair.1, pair.0); }
fn main() {
    let mut value = None;
    overwrite(&mut value, 8);
    println!("{:?}", value);
    let mut pair = (7, 6);
    rotate(&mut pair);
    println!("{:?}", pair);
}
