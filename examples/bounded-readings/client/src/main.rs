fn main() {
    let mut samples = Vec::new();
    for arg in std::env::args().skip(1) {
        samples.push(arg.parse::<i32>().unwrap());
    }
    let values = levels::limit!(10, &samples,);
    println!("{:?}", values);
}
