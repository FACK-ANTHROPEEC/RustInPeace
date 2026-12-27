fn main() {
    let v = vec![7];
    let _ = v[{ println!("index"); 0 }];
    println!("{v:?}");
}
