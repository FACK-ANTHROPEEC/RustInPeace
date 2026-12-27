//@ error: E0119
#[derive(Default)]
struct Marker;

impl Default for Marker {
    fn default() -> Self { Marker }
}

fn main() {}
