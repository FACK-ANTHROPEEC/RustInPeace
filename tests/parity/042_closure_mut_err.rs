//@ error: E0596
// a closure that mutates a capture needs `mut` on its binding.
fn main() {
    let mut count = 0;
    let inc = || { count += 1; count };
    println!("{} {}", inc(), inc());
}
