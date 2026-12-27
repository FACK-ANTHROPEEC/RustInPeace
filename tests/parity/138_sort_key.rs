fn main() {
    let mut people = [("first", 3), ("second", 7), ("third", 3)];
    people.sort_by_key(|p| p.1);
    println!("{:?}", people);
    let mut range = [5, 3, 2, 1, 4];
    range[1..4].sort();
    println!("{:?}", range);
}
