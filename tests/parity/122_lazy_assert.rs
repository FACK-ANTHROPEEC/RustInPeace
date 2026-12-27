fn report() -> i32 { println!("message"); 7 }
fn main() {
    assert!(true, "{}", report());
    assert_eq!(41 + 1, 42, "{}", { println!("detail"); report() });
    assert_ne!(1, 2, "{}", report());
    println!("passed");
}
