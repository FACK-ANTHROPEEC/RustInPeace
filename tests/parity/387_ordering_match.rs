use std::cmp::Ordering::{Less, Equal, Greater};

fn main() {
    for x in [3, 4, 5] {
        let order = x.cmp(&4);
        let relation = match order { Less => "<", Equal => "=", Greater => ">" };
        println!("{x} {relation} 4 {:?} {}", order.reverse(), order as i8);
    }
}
