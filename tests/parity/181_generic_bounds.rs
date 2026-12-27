//@ error: E0277
fn copy<T: Copy>(x: T) -> T { x }
fn main() {
    let _s = copy::<String>(String::from("not copy"));
}
