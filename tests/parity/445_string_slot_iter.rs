fn main() {
    let mut inferred = vec!["alpha", "beta", "gamma"];
    for s in inferred.iter_mut() {
        *s = match s {
            &mut "beta" => "middle",
            _ => "edge",
        };
    }
    let mut typed: Vec<&str> = vec!["x", "y"];
    for s in &mut typed {
        *s = "z";
    }
    println!("{:?} {:?}", inferred, typed);
}
