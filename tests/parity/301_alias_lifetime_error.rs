//@ error: E0621
type Ref<'a> = &'a i32;
fn pick<'a>(_a: Ref<'a>, b: Ref<'_>) -> Ref<'a> { b }
fn main() {}
