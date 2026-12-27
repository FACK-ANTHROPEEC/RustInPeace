fn main() {
    let mut v = vec![1, 2, 3];
    let owned: Vec<i32> = v.iter().copied().collect();
    v.push(9);
    let refs = v.iter().filter(|&&x| x >= 2).collect::<Vec<_>>();
    println!("{:?} {:?}", owned, refs);
    let names = vec![String::from("cat"), String::from("owl")];
    let cloned: Vec<String> = names.iter().cloned().collect();
    println!("{:?} {:?}", cloned, names);
}
