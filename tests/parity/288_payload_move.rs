//@ error: E0505
fn main() {
    let data = Some(String::from("text"));
    let Some(ref n) = data else { return; };
    let moved = data;
    println!("{n}");
}
