//@ error: E0596
enum Value { N(i32) }

impl Value {
    fn increment(&self) {
        match *self {
            Value::N(ref mut n) => *n += 1,
        }
    }
}

fn main() {
    Value::N(0).increment();
}
