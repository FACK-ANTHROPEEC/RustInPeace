//! Timetable data is deliberately unordered. Preserve file order on ties.
pub use clock::Time;

pub fn departures(now: Time) -> Result<Vec<(Time, String)>, String> {
    let mut trains = Vec::new();
    for (i, line) in include_str!("departures.txt").lines().enumerate() {
        let row = i + 1;
        let (text, place) = line
            .split_once(' ')
            .ok_or_else(|| format!("line {row} has no destination"))?;
        let at = Time::parse(text).ok_or_else(|| format!("line {row} has an invalid time"))?;
        if at.minutes >= now.minutes {
            trains.push((at, place.to_string()));
        }
    }
    trains.sort_by_key(|train| train.0.minutes);
    Ok(trains)
}
