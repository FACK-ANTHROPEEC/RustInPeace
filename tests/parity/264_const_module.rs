mod sizes {
    pub const N: usize = 2;
    pub fn buf() -> [i32; N + 1] { [1; N + 1] }
}

fn main() {
    let data: [i32; sizes::N + 1] = sizes::buf();
    println!("{data:?}");
}
