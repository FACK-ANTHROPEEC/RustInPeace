// Generics: generic fns, generic structs, generic enums, generic impls,
// and simple builtin bounds (`T: Copy`, `T: PartialOrd`).
// Types are erased at codegen time (Python doesn't care); all checking and
// inference happens in the checker.

#[derive(Debug)]
struct Pair<T> {
    first: T,
    second: T,
}

impl<T> Pair<T> {
    fn new(a: T, b: T) -> Pair<T> {
        Pair { first: a, second: b }
    }
}

impl<T: Clone> Pair<T> {
    fn swapped(&self) -> Pair<T> {
        Pair { first: self.second.clone(), second: self.first.clone() }
    }
}

impl<T: Copy> Pair<T> {
    fn first(&self) -> T {
        self.first
    }
}

struct Bag<T> {
    items: Vec<T>,
}

impl<T> Bag<T> {
    fn add(&mut self, x: T) {
        self.items.push(x);
    }

    fn len(&self) -> usize {
        self.items.len()
    }
}

#[derive(Debug)]
enum List<T> {
    Cons(T, Box<List<T>>),
    Nil,
}

enum Either<L, R> {
    Left(L),
    Right(R),
}

fn id<T>(x: T) -> T {
    x
}

fn dup<T: Copy>(x: T) -> (T, T) {
    (x, x)
}

fn largest<T: Copy + PartialOrd>(a: T, b: T) -> T {
    if a > b { a } else { b }
}

fn first_of<T: Copy>(v: Vec<T>) -> Option<T> {
    if v.is_empty() {
        None
    } else {
        Some(v[0])
    }
}

fn nil<T>() -> List<T> {
    List::Nil
}

fn list_len<T>(l: List<T>) -> i64 {
    match l {
        List::Cons(_, rest) => 1 + list_len(*rest),
        List::Nil => 0,
    }
}

fn describe(e: Either<i64, String>) -> String {
    match e {
        Either::Left(n) => format!("left {}", n),
        Either::Right(s) => s,
    }
}

fn main() {
    // inference from field values
    let p = Pair { first: 1, second: 2 };
    println!("p = {:?}", p);

    // explicit annotation + generic methods
    let q: Pair<i64> = Pair::new(10, 20);
    println!("q = {:?}, swapped = {:?}, first = {}", q, q.swapped(), q.first());

    // the same Pair<T> at another type: String is not Copy
    let names: Pair<String> = Pair {
        first: String::from("Ada"),
        second: String::from("Grace"),
    };
    println!("names = {:?}, swapped = {:?}", names, names.swapped());

    // generic functions
    println!("id(5) = {}, id(\"hi\") = {}", id(5), id("hi"));
    println!("dup(7) = {:?}", dup(7));
    println!("largest = {}, largest word = {}", largest(3, 9), largest("apple", "pear"));

    let v: Vec<i64> = vec![3, 1, 2];
    println!("first_of = {:?}", first_of(v));

    // generic struct + mut method, combined with item 10's iterator adapters
    let mut bag: Bag<i64> = Bag { items: Vec::new() };
    bag.add(10);
    bag.add(20);
    bag.add(30);
    println!("bag len = {}, doubled = {:?}", bag.len(), bag.items.iter().map(|x| x * 2).collect::<Vec<_>>());

    // recursive generic enum
    let xs: List<i64> = List::Cons(1, Box::new(List::Cons(2, Box::new(List::Nil))));
    println!("list_len = {}", list_len(xs));

    // unit generic variant: needs a type annotation
    let empty: List<i64> = nil();
    println!("nil = {:?}", empty);

    // two type parameters, explicit annotation picks them
    let left: Either<i64, String> = Either::Left(7);
    let right: Either<i64, String> = Either::Right(String::from("right"));
    println!("describe = {} / {}", describe(left), describe(right));

    // Vec<Pair<i64>> + iterators
    let pairs: Vec<Pair<i64>> = vec![
        Pair { first: 1, second: 2 },
        Pair { first: 3, second: 4 },
    ];
    let total: i64 = pairs.iter().map(|p| p.first).sum();
    println!("total of firsts = {}", total);
}
