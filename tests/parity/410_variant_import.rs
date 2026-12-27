enum Direction { North, South, East, West }
use Direction::{North, South, East, West};

fn main() {
    for d in [North, East, South, West] {
        println!("{}", match d { North => 0, East => 1, South => 2, West => 3 });
    }
}
