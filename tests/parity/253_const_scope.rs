const LEN: usize = { let a = 3; let b = a + 3; b * 4 };
const A: i32 = B * 2;
const B: i32 = { let a = 21; { let a = 5; let _ = a; } a };
const LETTER: char = 65u8 as char;
const SIZE: usize = "é🦀".len();

fn main() {
    let v = [7; { let n = 2; n + 1 }];
    println!("{LEN} {A} {B} {LETTER:?} {SIZE} {v:?}");
}
