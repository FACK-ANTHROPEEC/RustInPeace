const TABLE: [[u8; 3]; 2] = [[0; 3]; 2];

fn main() {
    let mut a = TABLE;
    a[1][0] = 1;
    println!("{a:?} {TABLE:?}");
}
