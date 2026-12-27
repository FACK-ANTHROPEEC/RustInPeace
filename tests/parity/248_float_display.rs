fn main() {
    let x = 0.1f32;
    println!("{} {:?} {:?} {:.8} {}", x + x, x * x, [x], x * x, x.to_string());
    println!("{:?} {} {:.3}", 0.0 / 0.0, -0.0, 1e-9f64);
}
