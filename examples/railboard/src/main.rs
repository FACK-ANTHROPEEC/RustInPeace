//! Show the next three departures on a single service day.
use schedule::{departures, Time};

fn main() -> Result<(), String> {
    let input = std::env::args()
        .nth(1)
        .unwrap_or_else(|| "08:15".to_string());
    let now = Time::parse(&input).ok_or_else(|| format!("invalid time {input}, expected HH:MM"))?;
    let trains = departures(now)?;
    if trains.is_empty() {
        println!("No more departures today");
    }
    for (at, destination) in trains.into_iter().take(3) {
        println!("{}", screen::row(now, at, &destination));
    }
    Ok(())
}

#[test]
fn includes_current_minute() {
    let now = Time::parse("08:15").unwrap();
    let trains = departures(now).unwrap();
    assert_eq!(trains[0].0.minutes, now.minutes);
    assert_eq!(trains[0].1, "Harbour");
}

#[test]
fn closes_for_the_night() {
    let now = Time::parse("23:59").unwrap();
    assert!(departures(now).unwrap().is_empty());
}
