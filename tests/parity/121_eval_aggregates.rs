struct Pair { a: i32, b: i32 }
fn tap(x: i32) -> i32 { println!("tap {}", x); x }
fn main() {
    let p = Pair { b: tap(1), a: { tap(2) } };
    let t = (tap(3), { tap(4) });
    let v = vec![tap(5), { tap(6) }];
    let a = [tap(7), { tap(8) }];
    println!("{} {} {:?} {:?} {:?}", p.a, p.b, t, v, a);
}
