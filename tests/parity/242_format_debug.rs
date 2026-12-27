#[derive(Debug)]
struct Point { x: i32, y: i32 }

fn main() {
    let points = vec![Point { x: 3, y: -2 }, Point { x: 1, y: 4 }];
    println!("{points:#?}");
    println!("{:#?}", Some(("é", [1, 2], true)));
    println!("{:?} {:?} {:?}", (1, ()), (), Some(()));
}
