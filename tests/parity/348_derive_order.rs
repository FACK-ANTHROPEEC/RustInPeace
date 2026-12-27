#[derive(Debug, PartialEq, Eq, PartialOrd, Ord)]
enum Job { Urgent(u8), Normal { id: u8 }, Idle }

fn main() {
    let mut work = vec![Job::Idle, Job::Urgent(7), Job::Normal { id: 2 }, Job::Urgent(3)];
    work.sort();
    println!("{work:?}");
    println!("{:?}", work.into_iter().max());
}
