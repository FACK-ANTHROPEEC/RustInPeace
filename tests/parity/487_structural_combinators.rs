fn main() {
    let mut value: Option<i32> = None;
    *value.get_or_insert_default() += 3;
    *value.insert(6) *= 2;
    let a = value.take_if(|x| { *x += 1; *x % 2 == 0 });
    let b = value.take_if(|x| *x > 10);
    println!("{a:?} {b:?} {value:?}");
    let left: Result<i32, u8> = Err(4);
    let other: Result<bool, u8> = Ok(true);
    println!("{:?}", left.and(other).inspect_err(|x| println!("error {}", x)));
    let payload = 9;
    let item: Result<&i32, u8> = Ok(&payload);
    let nested: Result<Result<i32, u8>, u8> = Ok(item.copied());
    println!("{:?}", nested.flatten().inspect(|x| println!("ok {}", x)));
}
