enum Meter {
    Reading(i32),
}

impl Meter {
    fn adjust(&mut self, delta: i32) {
        let alias = self;
        let Meter::Reading(ref mut value) = *alias;
        *value += delta;
    }

    fn reading(&self) -> i32 {
        match *self {
            Meter::Reading(value) => value,
        }
    }

    fn slot(&mut self) -> &mut i32 {
        match self {
            Meter::Reading(value) => value,
        }
    }
}

fn main() {
    let mut meter = Meter::Reading(8);
    meter.adjust(2);
    *meter.slot() *= 3;
    println!("{}", meter.reading());
}
