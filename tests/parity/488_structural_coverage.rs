//@ error: E0004
fn incomplete(xs: &[bool]) {
    match xs {
        [] => (),
        [true, ..] => (),
        [false, _, ..] => (),
    }
}
fn main() { incomplete(&[]); }
