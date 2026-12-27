fn main() {
    let xs = [1, 3, 5, 5, 8, 12];
    println!("{} {}", xs.partition_point(|x| *x < 5), xs.partition_point(|x| *x <= 5));
    let empty: [u8; 0] = [];
    println!("{:?} {}", empty.binary_search(&7), empty.partition_point(|x| *x < 3));
}
