//@ error: E0423
struct Score(u8);
type Count = Score;
fn main() {
    let _ = Count(4);
}
