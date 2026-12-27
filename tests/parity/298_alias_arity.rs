//@ error: E0107
type Items<T> = Vec<T>;
fn main() {
    let _: Items<u8, bool> = vec![];
}
