//@ error: E0597
// a reference to a block-local value cannot escape the block.
fn main() {
    let r = {
        let x = 5;
        &x
    };
    println!("{}", r);
}
