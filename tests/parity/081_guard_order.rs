fn inspect(pair: Option<(i32, i32)>) -> i32 {
    match pair {
        Some((a, 1)) | Some((1, a)) if a == 3 || { println!("guard {}", a); a == 2 } => a,
        Some((x, y)) if { println!("fallback"); x > y } => 10,
        Some(_) => 0,
        None => -1,
    }
}
fn main() {
    println!("{}", inspect(None));
    println!("{}", inspect(Some((1, 3))));
    println!("{}", inspect(Some((2, 1))));
    println!("{}", inspect(Some((9, 1))));
}
