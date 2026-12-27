fn start() -> usize { println!("from"); 1 }
fn main() {
    let a = [1, 2, 3, 4];
    let p = &a[start()..{ println!("to"); 3 }];
    println!("{:?}", p);
    for i in start()..({ println!("end"); 3 }) { println!("{}", i); }
}
