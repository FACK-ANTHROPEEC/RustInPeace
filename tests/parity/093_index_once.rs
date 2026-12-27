fn index() -> usize { println!("index"); 0 }
fn rhs() -> i32 { println!("rhs"); 8 }
fn main() {
    let mut data = [1, 2];
    data[index()] += rhs();
    data[index()] = rhs();
    let slot = &mut data[index()];
    *slot *= 3;
    println!("{:?}", data);
}
