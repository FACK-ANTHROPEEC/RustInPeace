type Ref<'a, T> = &'a T;

fn first<'a>(a: Ref<'a, i32>, _b: Ref<'_, i32>) -> Ref<'a, i32> { a }

fn main() {
    let a = 5;
    let mut b = 7;
    let r = first(&a, &b);
    b += 1;
    println!("{r} {b}");
}
