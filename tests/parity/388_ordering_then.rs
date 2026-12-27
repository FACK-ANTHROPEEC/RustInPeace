fn main() {
    let mut calls = 0;
    for n in [1, 2, 3] {
        let rank = n.cmp(&2).then_with(|| {
            calls += 1;
            3.cmp(&2)
        });
        println!("{rank:?} {calls} {} {}", rank.is_lt(), rank.is_ge());
    }
}
