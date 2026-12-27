// block / if / match in arbitrary value positions.
fn sign_word(n: i64) -> &'static str {
    if n > 0 { "positive" } else if n < 0 { "negative" } else { "zero" }
}

fn shout(s: String) -> String {
    let mut out = s;
    out.push_str("!");
    out
}

fn main() {
    println!("{}", sign_word(-3));
    println!("{}", sign_word(0));
    println!("{}", sign_word(9));

    // if as an argument
    let label = String::from(if 3 > 2 { "three" } else { "nope" });
    println!("{}", label);

    // if on both sides of a binary operator
    let total = (if true { 10 } else { 20 }) + if false { 1 } else { 2 };
    println!("total = {}", total);

    // multi-statement branches, not just single expressions
    let w = if total > 10 {
        let k = total * 2;
        k + 1
    } else {
        let k = 0;
        k
    };
    println!("w = {}", w);

    // match in a let binding, with guards
    let tier = match total {
        t if t > 20 => String::from("high"),
        t if t > 10 => format!("mid {}", t),
        _ => String::from("low"),
    };
    println!("tier = {}", tier);

    // match as a call argument, nested in other expressions
    println!("{}", shout(match 1 {
        1 => String::from("one"),
        _ => String::from("other"),
    }));

    // block expression
    let x = {
        let a = 5;
        let b = 6;
        a * b
    };
    println!("block = {}", x);

    let y = { 10 } + { 20 };
    println!("y = {}", y);

    // if let in value position with a block tail
    let opt = Some(7);
    let doubled = if let Some(n) = opt {
        let twice = n * 2;
        twice
    } else {
        0
    };
    println!("doubled = {}", doubled);

    // a diverging branch is fine in value position
    let z = if x < 0 { return; } else { x };
    println!("z = {}", z);
}
