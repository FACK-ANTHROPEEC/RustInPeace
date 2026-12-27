struct State { data: String }
fn main() {
    let item = State { data: String::new() };
    drop(item);
    let _ = item.data;
    let flag: bool;
    let _ = flag;
    println!("ok");
}
