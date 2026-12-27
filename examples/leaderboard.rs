//! Rank players by total score. Break ties for display, share the rank itself.
use std::cmp::Ordering;
use std::collections::BTreeMap;
use std::fmt;

const SCORES: &str = include_str!("data/scores.tsv");

#[derive(Debug)]
struct Standing {
    player: String,
    points: i32,
    games: usize,
}

impl fmt::Display for Standing {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{:<8} {:>5} {:>5}", self.player, self.points, self.games)
    }
}

fn by_score(a: &Standing, b: &Standing) -> Ordering {
    b.points
        .cmp(&a.points)
        .then_with(|| a.games.cmp(&b.games))
        .then_with(|| a.player.cmp(&b.player))
}

fn standings(text: &str) -> Result<Vec<Standing>, String> {
    let mut scores: BTreeMap<String, Vec<i32>> = BTreeMap::new();
    for (i, raw) in text.lines().enumerate() {
        let line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        let row = i + 1;
        let (name, points) = line
            .split_once('\t')
            .ok_or_else(|| format!("line {row}: expected a tab"))?;
        let score = points
            .parse::<i32>()
            .map_err(|_| format!("line {row}: invalid score"))?;
        scores.entry(name.to_string()).or_default().push(score);
    }

    let mut board = Vec::new();
    for (player, games) in scores {
        let points = games.iter().copied().sum::<i32>();
        board.push(Standing {
            player,
            points,
            games: games.len(),
        });
    }
    board.sort_by(by_score);
    Ok(board)
}

fn rank(board: &[Standing], points: i32) -> usize {
    board.partition_point(|s| s.points > points) + 1
}

fn main() -> Result<(), String> {
    let board = standings(SCORES)?;
    println!("Rank  Player   Score Games");
    for row in &board {
        println!("{:>4}  {}", rank(&board, row.points), row);
    }
    Ok(())
}

#[test]
fn tied_scores_share_a_rank() {
    let board = standings("B\t7\nA\t3\nA\t4\nC\t6").unwrap();
    assert_eq!(board[0].player, "B");
    assert_eq!(rank(&board, 7), 1);
    assert_eq!(rank(&board, 6), 3);
}

#[test]
fn bad_score_reports_physical_line() {
    let error = standings("# comment\n\nP\tbad").unwrap_err();
    assert_eq!(error, "line 3: invalid score");
}

#[test]
fn blank_file_has_no_players() {
    assert!(standings(" \n# no games\n").unwrap().is_empty());
}
