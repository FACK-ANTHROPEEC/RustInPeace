#[derive(Clone, Debug)]
struct Row(Vec<i32>);

fn main() {
    let mut rows = vec![Row(vec![1]); 3];
    rows[1].0.push(4);
    println!("{rows:?}");
}
