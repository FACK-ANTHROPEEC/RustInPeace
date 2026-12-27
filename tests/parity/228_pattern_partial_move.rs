struct Pair { left: String, right: String }
fn main() {
    let pair = Pair { left: String::from("L"), right: String::from("R") };
    let Pair { left, .. } = pair;
    println!("{} {}", left, pair.right);
    let other = Pair { left: String::from("up"), right: String::from("down") };
    let Pair { ref left, right } = other;
    println!("{} {} {}", left, right, other.left);
}
