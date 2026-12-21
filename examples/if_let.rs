// if let / while let: pattern-matching conditionals.
fn main() {
    let top = Some(42);
    if let Some(x) = top {
        println!("top is {}", x);
    }

    let nothing: Option<i64> = None;
    if let Some(x) = nothing {
        println!("unreachable {}", x);
    } else {
        println!("nothing there");
    }

    // if let in value position
    let r = if let Some(x) = nothing { x } else { -1 };
    println!("r = {}", r);

    // else if let chains
    let code = Some(404);
    if let Some(200) = code {
        println!("ok");
    } else if let Some(c) = code {
        println!("code = {}", c);
    } else {
        println!("no code");
    }

    // tuple pattern in if let
    let pair = (7, 8);
    if let (a, b) = pair {
        println!("pair = {} + {} = {}", a, b, a + b);
    }

    // while let drains a stack
    let mut stack: Vec<i64> = Vec::new();
    stack.push(1);
    stack.push(2);
    stack.push(3);
    let mut sum = 0;
    while let Some(x) = stack.pop() {
        println!("pop {}", x);
        sum = sum + x;
    }
    println!("sum = {}, empty = {}", sum, stack.is_empty());
}
