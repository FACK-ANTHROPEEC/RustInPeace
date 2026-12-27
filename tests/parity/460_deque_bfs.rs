use std::collections::VecDeque;

fn main() {
    let edges: [[usize; 2]; 6] = [[1, 2], [3, 4], [4, 5], [1, 4], [2, 5], [0, 2]];
    let mut dist = [usize::MAX; 6];
    let mut pending = VecDeque::new();
    pending.push_back(0usize);
    dist[0] = 0;
    while let Some(node) = pending.pop_front() {
        for dest in edges[node] {
            if dist[dest] == usize::MAX {
                dist[dest] = dist[node] + 1;
                pending.push_back(dest);
            }
        }
    }
    println!("{dist:?}");
}
