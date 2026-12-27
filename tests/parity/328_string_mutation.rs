fn edit(s: &mut String) -> Option<char> {
    s.push_str("end");
    s.push('猫');
    s.pop()
}

fn main() {
    let mut text: String = Default::default();
    println!("{:?}", edit(&mut text));
    println!("{text}");
    text.clear();
    println!("{:?}", text.pop());
}
