//@ error: E0594
fn main() {
    let mut n = 1;
    let inner = &mut n;
    let mut middle = &inner;
    let outer = &mut middle;
    ***outer = 7;
    println!("{}", n);
}
