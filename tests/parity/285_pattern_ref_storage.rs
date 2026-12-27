fn main() {
    let mut number = 3;
    let ref mut saved = number;
    *saved += 2;
    println!("{number}");

    let mut pair = (1, (2, 3));
    let (x, (ref mut y, ref mut z)) = pair;
    *y += x;
    *z += *y;
    println!("{pair:?}");

    let mut data = [2, 3];
    let ref mut head = data[0];
    *head += 3;
    println!("{data:?}");
}
