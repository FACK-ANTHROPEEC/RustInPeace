fn main() {
    let mut value = Some(41);
    for n in &mut value { *n += 1; }
    for n in value { println!("{n}"); }
    for n in Err::<u8, &str>("unused") { println!("{n}"); }
}
