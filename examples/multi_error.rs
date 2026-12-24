// Three independent type errors in one file.
// `python -m rustinpeace check examples/multi_error.rs` reports all three
// (sorted by line) and ends with "aborting due to 3 previous errors".

fn first() -> i64 {
    let a: i64 = true;
    1
}

fn second() -> bool {
    let b: bool = 42;
    false
}

fn main() {
    let c: char = "x";
}
