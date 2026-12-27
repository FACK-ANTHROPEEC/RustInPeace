//@ error: E0004
struct Flags { loaded: bool, active: bool }
fn main() {
    let f = Flags { loaded: true, active: false };
    match f { Flags { loaded: true, .. } => {} }
}
