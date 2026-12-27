//@ error: E0515
fn view(n: &i32) -> &i32 { n }
fn wrong<'a>(flag: bool) -> &'a i32 {
    let local = 5;
    if flag { view(&local) } else { &42 }
}
fn main() {}
