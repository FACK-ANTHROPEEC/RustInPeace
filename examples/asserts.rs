// assert! / assert_eq!: compile-time type checks, readable runtime panics
// (exit code 101) showing both sides and an optional format message.

fn check_positive(n: i64) {
    assert!(n > 0, "expected a positive number, got {}", n);
}

fn main() {
    assert!(1 + 1 == 2);
    assert_eq!(2 * 3, 6);
    check_positive(5);
    assert_eq!(10 / 2, 5, "integer division works");
    println!("all assertions passed");
}
