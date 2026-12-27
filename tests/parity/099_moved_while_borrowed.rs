//@ error: E0505
struct Record { data: String }
fn main() {
    let row = Record { data: String::new() };
    let r = &row.data;
    drop(row.data);
    println!("{}", r);
}
