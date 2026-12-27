const fn size(n: usize) -> usize { n * 2 }
const N: usize = 2;
const XS: [u8; size(N)] = [5; N + 2];
const PAIR: (u8, bool) = (XS[1], true);

fn main() {
    let mut data = XS;
    data[0] = 2;
    let nested: [[i32; N + 1]; size(1)] = [[-1; 3]; 2];
    println!("{data:?} {XS:?} {PAIR:?} {nested:?}");
}
