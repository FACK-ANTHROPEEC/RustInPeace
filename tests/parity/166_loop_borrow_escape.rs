//@ error: E0597
fn main() {
    let r = loop {
        let local = 5;
        break &local;
    };
    println!("{}", r);
}
