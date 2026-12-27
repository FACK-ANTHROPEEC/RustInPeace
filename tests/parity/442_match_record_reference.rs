#[derive(Debug)]
enum Request {
    Ready { label: String, pos: (i32, i32) },
    Idle,
}

fn update(req: &mut Request) {
    match *req {
        Request::Ready { ref mut label, pos: (ref mut x, ref mut y) } if *x < 3 => {
            label.push('!');
            *x += 2;
            *y += *x;
        }
        _ => {}
    }
}

fn main() {
    let mut req = Request::Ready { label: String::from("A"), pos: (1, 2) };
    update(&mut req);
    update(&mut req);
    update(&mut Request::Idle);
    println!("{:?}", req);
}
