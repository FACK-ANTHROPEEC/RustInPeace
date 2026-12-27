//@ release
fn main() {
    let mut n = 0;
    debug_assert!({ n += 1; false });
    debug_assert_eq!(n, 1, "n={n}");
    debug_assert_ne!(n, 0);
    println!("{n}");
}
