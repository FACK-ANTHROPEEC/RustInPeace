fn main() {
    let data = (String::from("left"), (String::from("center"), String::from("right")));
    let (left, (_, right)) = data;
    println!("{} {} {}", left, data.1.0, right);
}
