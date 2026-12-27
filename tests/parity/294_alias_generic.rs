mod matrix {
    pub const N: usize = 2;
    pub type Row<T> = [T; N + 1];
    pub type Table<T> = Vec<Row<T>>;
}

use matrix::Table;

fn main() {
    let mut cells = Table::<u8>::new();
    cells.push([1, 2, 3]);
    println!("{cells:?}");
}
