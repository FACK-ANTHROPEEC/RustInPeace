fn main() {
    let ok = Ok::<i32, &str>(3);
    let err = Err::<i32, &str>("bad");
    println!("{:?} {:?}", ok.map(|x| x * 2), err.map_err(|s| s.len()));
    println!("{:?}", ok.and_then(|n| if n > 0 { Ok(n + 1) } else { Err("bad") }));
    let fallback = err.or_else(|s| Ok::<i32, ()>(s.len() as i32));
    println!("{:?} {} {:?}", fallback, err.unwrap_err(), err.err());
    let a = Some(Ok::<i32, &str>(4)).transpose();
    let b = Ok::<Option<i32>, &str>(Some(5)).transpose();
    println!("{:?} {:?}", a, b);
}
