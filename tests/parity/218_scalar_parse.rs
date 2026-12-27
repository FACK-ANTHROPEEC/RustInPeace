fn main() {
    let x = "3.75".parse::<f64>().unwrap();
    let y = "1e2".parse::<f32>().unwrap();
    println!("{} {} {:?} {:?}", x, y, "true".parse::<bool>(), "false".parse::<bool>());
    println!("{:?} {:?}", "abc".parse::<i32>(), "999".parse::<u8>());
    println!("{:?} {:?}", "a".parse::<char>(), "no".parse::<bool>());
}
