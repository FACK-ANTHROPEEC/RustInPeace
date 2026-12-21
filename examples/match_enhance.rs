// match enhancements: guards, | or-patterns, @ bindings, nested patterns.
enum Token {
    Num(i64),
    Op(i64),
}

fn describe(t: Token) -> String {
    match t {
        Token::Num(n) | Token::Op(n) if n == 0 => String::from("zero"),
        Token::Num(n) if n < 0 => format!("negative number {}", n),
        Token::Num(n) => format!("number {}", n),
        Token::Op(n) if n == 1 || n == 2 => format!("add/sub {}", n),
        Token::Op(n) => format!("op {}", n),
    }
}

fn classify(n: i64) -> String {
    match n {
        x @ (1 | 2 | 3) => format!("small: {}", x),
        x @ 4 => format!("exactly {}", x),
        n if n < 0 => format!("negative {}", n),
        n => format!("big {}", n),
    }
}

fn unwrap_twice(o: Option<Option<i64>>) -> i64 {
    match o {
        Some(Some(x)) => x,
        Some(None) => -1,
        None => -2,
    }
}

fn main() {
    let tokens = vec![
        Token::Num(0),
        Token::Num(-7),
        Token::Num(5),
        Token::Op(2),
        Token::Op(9),
    ];
    for t in tokens {
        println!("{}", describe(t));
    }

    println!("{}", classify(-5));
    println!("{}", classify(2));
    println!("{}", classify(4));
    println!("{}", classify(100));

    println!("{}", unwrap_twice(Some(Some(7))));
    println!("{}", unwrap_twice(Some(None)));
    println!("{}", unwrap_twice(None));
}
