#[derive(Debug)]
enum Stage { Open(i32), Closed }

fn exchange(a: &mut Stage, b: &mut Stage) {
    std::mem::swap(&mut *a, b);
    if let Stage::Open(ref mut n) = *b {
        *n += 10;
    }
}

fn main() {
    let mut a = Stage::Open(3);
    let mut b = Stage::Closed;
    exchange(&mut a, &mut b);
    println!("{:?} {:?}", a, b);
}
