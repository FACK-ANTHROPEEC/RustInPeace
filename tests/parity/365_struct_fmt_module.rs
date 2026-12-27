mod inventory {
    #[derive(Debug)]
    pub struct Count { pub n: usize }

    const LIMIT: usize = 4;
    pub fn show() {
        let quantity = Count { n: 2 };
        println!("{quantity:?} / {LIMIT}");
    }
}

fn main() { inventory::show(); }
