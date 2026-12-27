enum Packet {
    Pending(Option<i32>),
    End,
}

impl Iterator for Packet {
    type Item = i32;

    fn next(&mut self) -> Option<i32> {
        match *self {
            Packet::Pending(ref mut item) => item.take(),
            Packet::End => None,
        }
    }
}

fn main() {
    for packet in [Packet::Pending(Some(42)), Packet::Pending(None), Packet::End] {
        for id in packet {
            println!("{id}");
        }
    }
}
