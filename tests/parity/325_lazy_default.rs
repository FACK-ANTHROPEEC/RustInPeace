#[derive(Debug)]
struct Ticket(i32);

impl Default for Ticket {
    fn default() -> Self {
        println!("make");
        Ticket(7)
    }
}

fn main() {
    let found = Some(Ticket(3));
    let missing: Option<Ticket> = None;
    println!("{:?}", found.unwrap_or_default());
    println!("{:?}", missing.unwrap_or_default());
    let batch: [Ticket; 2] = Default::default();
    println!("{batch:?}");
}
