fn transform(view: &mut [i32]) {
    view.sort_unstable();
    view.swap(0, 2);
    view.rotate_left(1);
    view.rotate_right(3);
    view.reverse();
}
fn main() {
    let mut data = vec![99, 7, 5, 3, 9, 88];
    transform(&mut data[1..5]);
    println!("{:?}", data);
    let (front, back) = data.split_at(3);
    println!("{:?} {:?}", front, back);
}
