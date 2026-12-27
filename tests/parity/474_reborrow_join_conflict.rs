//@ error: E0506
fn main() {
    let mut x = 1;
    let mut y = 3;
    let a = &mut x;
    let b = &mut y;
    let slot: &mut i32 = if x_is_first() { a } else { b };
    *a = 4;
    println!("{}", slot);
}

fn x_is_first() -> bool { false }
