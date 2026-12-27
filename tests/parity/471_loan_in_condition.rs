//@ error: E0506
fn main() {
    let mut value = 1;
    let view = &value;
    if { value = 2; true } {
        println!("{}", view);
    }
}
