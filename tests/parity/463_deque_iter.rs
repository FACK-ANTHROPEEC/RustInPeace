use std::collections::VecDeque as Queue;

fn main() {
    let mut q: Queue<u64> = (0..6).collect();
    q.retain_mut(|n| { *n *= 2; *n % 4 == 0 });
    for n in (&mut q).into_iter() { *n += 1; }
    let reversed = q.iter().rev().copied().collect::<Queue<_>>();
    println!("{q:?} {reversed:?}");
    let v = Vec::from(reversed);
    let mut copied = Queue::from(v);
    copied.resize(6, 20);
    let range: Queue<_> = copied.drain(1..=3).collect();
    println!("{range:?} {copied:?}");
    let fallible: Option<Queue<_>> = range.into_iter().map(Some).collect();
    println!("{fallible:?}");
}
