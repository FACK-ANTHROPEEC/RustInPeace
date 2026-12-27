fn run(x: i32) {
    let word = String::from("ok");
    match x {
        0 => { drop(word); return; },
        1 => { drop(word); return; },
        _ => {}
    }
    println!("{}", word);
    let other = String::from("done");
    if x > 5 { drop(other); return; }
    loop { drop(other); break; }
    let item = String::from("still here");
    let _ = item;
    println!("{}", item);
}
fn main() { run(0); run(1); run(2); run(6); }
