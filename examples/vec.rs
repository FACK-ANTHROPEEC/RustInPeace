// Vec<T>, borrows, methods, and a loop that indexes.
fn sum(v: &Vec<i64>) -> i64 {
    let mut total = 0;
    for x in v {
        total = total + x;
    }
    total
}

fn main() {
    let mut v: Vec<i64> = Vec::new();
    v.push(1);
    v.push(2);
    v.push(3);
    println!("len = {}", v.len());
    println!("sum = {}", sum(&v));
    let last = v.pop();
    println!("popped = {:?}", last);
    println!("v = {:?}", v);

    let mut i = 0;
    while i < v.len() {
        println!("v[{}] = {}", i, v[i]);
        i = i + 1;
    }
}
