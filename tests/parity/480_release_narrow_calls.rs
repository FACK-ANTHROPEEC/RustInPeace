//@ release
fn trace(n: i8) -> i8 {
    print!("{n} ");
    n
}

fn main() {
    let x = trace(127).wrapping_add(trace(1));
    let y = x.wrapping_neg().wrapping_mul(3).wrapping_sub(1);
    let z = !((y as u8).wrapping_add(200));
    println!("{x} {y} {z} {}", (255u8 as i8).wrapping_neg());
}
