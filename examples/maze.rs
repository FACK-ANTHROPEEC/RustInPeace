//! Find a shortest route through an ASCII maze, then draw the path.
use std::collections::VecDeque;
use std::path::PathBuf;

const SAMPLE: &str = include_str!("data/maze.txt");

fn endpoint(cells: &[u8], marker: u8) -> Result<usize, String> {
    let mut found = None;
    for (i, &cell) in cells.iter().enumerate() {
        if cell == marker {
            if found.is_some() {
                return Err(format!("duplicate {}", marker as char));
            }
            found = Some(i);
        }
    }
    found.ok_or_else(|| format!("missing {}", marker as char))
}

fn solve(text: &str) -> Result<String, String> {
    let mut cells = Vec::new();
    let mut width = 0usize;
    for (row, line) in text.lines().enumerate() {
        if row == 0 {
            width = line.len();
        }
        if width == 0 || line.len() != width {
            return Err(format!("wrong width on line {}", row + 1));
        }
        for cell in line.bytes() {
            if cell != b'#' && cell != b'.' && cell != b'S' && cell != b'E' {
                return Err(format!("invalid tile on line {}", row + 1));
            }
            cells.push(cell);
        }
    }
    let start = endpoint(&cells, b'S')?;
    let end = endpoint(&cells, b'E')?;
    let mut parent = vec![usize::MAX; cells.len()];
    let mut pending = VecDeque::new();
    parent[start] = start;
    pending.push_back(start);
    while let Some(pos) = pending.pop_front() {
        if pos == end {
            break;
        }
        let mut neighbors = Vec::new();
        if pos % width > 0 { neighbors.push(pos - 1); }
        if pos % width + 1 < width { neighbors.push(pos + 1); }
        if pos >= width { neighbors.push(pos - width); }
        if pos + width < cells.len() { neighbors.push(pos + width); }
        for next in neighbors {
            if cells[next] != b'#' && parent[next] == usize::MAX {
                parent[next] = pos;
                pending.push_back(next);
            }
        }
    }
    if parent[end] == usize::MAX {
        return Err("no route".to_string());
    }

    let mut pos = end;
    let mut steps = 0;
    while pos != start {
        pos = parent[pos];
        if pos != start {
            cells[pos] = b'*';
        }
        steps += 1;
    }
    let mut result = format!("{steps} steps\n");
    for row in cells.chunks(width) {
        for &cell in row {
            result.push(cell as char);
        }
        result.push('\n');
    }
    Ok(result)
}

fn main() -> Result<(), String> {
    let input = match std::env::args().nth(1) {
        Some(file) => {
            let path = PathBuf::from(file);
            std::fs::read_to_string(&path).map_err(|_| format!("cannot read {}", path.display()))?
        }
        None => SAMPLE.to_string(),
    };
    print!("{}", solve(&input)?);
    Ok(())
}

#[test]
fn shortest_route() {
    assert_eq!(solve("S..E\n....").unwrap(), "3 steps\nS**E\n....\n");
}

#[test]
fn row_edges_do_not_wrap() {
    assert_eq!(solve("##S\nE##").unwrap_err(), "no route");
}

#[test]
fn malformed_input() {
    assert_eq!(solve("SS.E").unwrap_err(), "duplicate S");
    assert_eq!(solve("S.\nE").unwrap_err(), "wrong width on line 2");
    assert_eq!(solve("S E").unwrap_err(), "invalid tile on line 1");
    assert_eq!(solve("...").unwrap_err(), "missing S");
}
