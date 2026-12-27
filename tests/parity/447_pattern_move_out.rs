//@ error: E0507
enum Cell { Text(String) }

fn steal(cell: &mut Cell) -> String {
    match cell {
        &mut Cell::Text(s) => s,
    }
}

fn main() {
    let mut cell = Cell::Text(String::from("data"));
    println!("{}", steal(&mut cell));
}
