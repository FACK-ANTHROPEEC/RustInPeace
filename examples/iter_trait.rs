struct Counter {
    n: i64,
}

impl Iterator for Counter {
    type Item = i64;

    fn next(&mut self) -> Option<i64> {
        if self.n >= 3 {
            None
        } else {
            let v = self.n;
            self.n = self.n + 1;
            Some(v)
        }
    }
}

fn main() {
    let mut c = Counter { n: 0 };
    let mut out: Vec<i64> = Vec::new();
    while let Some(v) = c.next() {
        out.push(v);
    }
    println!("manual next = {:?}", out);

    let c2 = Counter { n: 0 };
    let doubled: Vec<i64> = c2.map(|x| x * 2).collect();
    println!("mapped = {:?}", doubled);

    let c3 = Counter { n: 1 };
    let mut total = 0i64;
    for v in c3 {
        total = total + v;
    }
    println!("for total = {}", total);

    let c4 = Counter { n: 0 };
    let evens: Vec<i64> = c4.filter(|x| x % 2 == 0).collect();
    println!("evens = {:?}", evens);

    let c5 = Counter { n: 0 };
    let count = c5.count();
    println!("count = {}", count);
}
