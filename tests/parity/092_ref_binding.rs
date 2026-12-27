fn main() {
    let mut value = 11;
    let old = &value;
    let mut value = 9;
    value += 1;
    println!("{old} {value}");
    let r = &mut value;
    *r += 1;
    let r = &mut value;
    *r += 1;
    println!("{r}");
    value += 1;
    println!("{}", value);
}
