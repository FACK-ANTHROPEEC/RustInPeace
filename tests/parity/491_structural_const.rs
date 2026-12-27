const fn pair([x, y]: [i32; 2]) -> i32 { x + y }
const N: i32 = pair([3, 7]);
fn main() {
    for [a, b] in [[1, 2], [3, 4]] {
        println!("{} {}", N, pair([a, b]));
    }
}
