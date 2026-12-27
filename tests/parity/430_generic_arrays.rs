fn first<T: Copy>(row: [T; 2]) -> T { row[0] }
fn rows<T>(item: T) -> [Option<T>; 2] { [Some(item), None] }

fn main() {
    let output: [Option<u8>; 2] = rows(7);
    let item = first(output).unwrap();
    println!("{}", item.wrapping_add(250));
}
